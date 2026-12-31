'use strict'

function _isTextAgentChunk(e) {
  return Boolean(e && e.sessionUpdate === 'agent_message_chunk' && e.content && e.content.type === 'text')
}

function _pureTerminalDelta(e) {
  if (!e || e.sessionUpdate !== 'tool_call_update' || typeof e.toolCallId !== 'string') return null
  const keys = Object.keys(e)
  if (keys.length !== 3 || !e._meta || typeof e._meta !== 'object') return null
  const metaKeys = Object.keys(e._meta)
  if (metaKeys.length !== 1 || metaKeys[0] !== 'terminal_output_delta') return null
  const delta = e._meta.terminal_output_delta
  if (!delta || typeof delta !== 'object') return null
  const deltaKeys = Object.keys(delta)
  if (deltaKeys.length !== 1 || deltaKeys[0] !== 'data' || typeof delta.data !== 'string') return null
  return { toolCallId: e.toolCallId, data: delta.data }
}

function _cloneRow(row) {
  const e = row.event
  if (_isTextAgentChunk(e)) {
    return { ...row, event: { ...e, content: { ...e.content } } }
  }
  const term = _pureTerminalDelta(e)
  if (term) {
    return {
      ...row,
      event: {
        ...e,
        _meta: { terminal_output_delta: { data: term.data } }
      }
    }
  }
  return row
}

function mergeHistoryEvents(existing, incoming) {
  const base = Array.isArray(existing) ? existing : []
  const extra = Array.isArray(incoming) ? incoming : []
  if (!extra.length) return { events: base, changed: false }

  let maxSeq = 0
  for (const row of base) {
    if (Number.isFinite(row?.seq) && row.seq > maxSeq) maxSeq = row.seq
  }

  let out = null
  let changed = false
  for (const row of extra) {
    if (!row || typeof row !== 'object' || !row.event) continue
    if (Number.isFinite(row.seq) && maxSeq > 0 && row.seq <= maxSeq) continue
    if (Number.isFinite(row.seq) && row.seq > maxSeq) maxSeq = row.seq
    if (!out) out = base.slice()
    changed = true
    const last = out.length ? out[out.length - 1] : null
    if (last && _isTextAgentChunk(last.event) && _isTextAgentChunk(row.event)) {
      const merged = _cloneRow(last)
      merged.event.content.text += row.event.content.text || ''
      if (Number.isFinite(row.seq)) merged.seq = row.seq
      out[out.length - 1] = merged
      continue
    }
    const term = _pureTerminalDelta(row.event)
    if (term && last) {
      const prevTerm = _pureTerminalDelta(last.event)
      if (prevTerm && prevTerm.toolCallId === term.toolCallId) {
        const merged = _cloneRow(last)
        merged.event._meta.terminal_output_delta.data += term.data
        if (Number.isFinite(row.seq)) merged.seq = row.seq
        out[out.length - 1] = merged
        continue
      }
    }
    out.push(_cloneRow(row))
  }
  return { events: out || base, changed }
}

function maxEventSeq(events) {
  let max = 0
  for (const row of events || []) {
    if (Number.isFinite(row?.seq) && row.seq > max) max = row.seq
  }
  return max
}

function createHistoryCache({ transport, getServerUrl, maxMemory = 30 }) {
  const memory = new Map()
  const diskLoads = new Map()
  const persistTimers = new Map()

  const cacheKey = (pid, cid) => pid + '/' + (cid || 'main')

  function touchMemory(key, entry) {
    memory.delete(key)
    memory.set(key, entry)
    while (memory.size > maxMemory) {
      const oldest = memory.keys().next().value
      memory.delete(oldest)
    }
  }

  function reset() {
    memory.clear()
    diskLoads.clear()
    for (const timer of persistTimers.values()) clearTimeout(timer)
    persistTimers.clear()
  }

  function clearDisk() {
    reset()
    return transport({ historyCache: 'clear' }).catch(() => {})
  }

  function getMemory(pid, cid) {
    const url = getServerUrl()
    if (!url || !pid) return null
    const key = cacheKey(pid, cid)
    const entry = memory.get(key)
    if (!entry || entry.serverUrl !== url) return null
    touchMemory(key, entry)
    return entry
  }

  function schedulePersist(pid, cid, entry, immediate = false, delayMs = 400) {
    const url = entry.serverUrl
    if (!url) return
    const key = cacheKey(pid, cid)
    const existingTimer = persistTimers.get(key)
    if (existingTimer) {
      clearTimeout(existingTimer)
      persistTimers.delete(key)
    }
    const write = () => {
      persistTimers.delete(key)
      if (getServerUrl() !== url) return
      transport({
        historyCache: 'put',
        url,
        projectId: pid,
        chatId: cid || 'main',
        data: { v: 2, lastSeq: entry.lastSeq, events: entry.events }
      }).catch(() => {})
    }
    if (immediate) write()
    else persistTimers.set(key, setTimeout(write, delayMs))
  }

  async function load(pid, cid) {
    const url = getServerUrl()
    const normalizedCid = cid || 'main'
    if (!url || !pid) return { serverUrl: '', lastSeq: 0, events: [], version: 0, diskLoaded: true }
    const key = cacheKey(pid, normalizedCid)
    const cached = memory.get(key)
    if (cached && cached.serverUrl === url && cached.diskLoaded) {
      touchMemory(key, cached)
      return cached
    }
    const loadKey = url + '\0' + key
    if (diskLoads.has(loadKey)) return diskLoads.get(loadKey)
    const promise = (async () => {
      let disk = null
      try {
        disk = await transport({
          historyCache: 'get',
          url,
          projectId: pid,
          chatId: normalizedCid
        })
      } catch {}
      const existing = memory.get(key)
      if (existing && existing.serverUrl === url && existing.events.length) {
        existing.diskLoaded = true
        return existing
      }
      const valid = disk && disk.v === 2 && Array.isArray(disk.events)
      const events = valid ? disk.events : []
      const lastSeq = valid && Number.isFinite(disk.lastSeq)
        ? Math.max(disk.lastSeq, maxEventSeq(events))
        : maxEventSeq(events)
      const entry = {
        serverUrl: url,
        lastSeq,
        events,
        version: events.length ? 1 : 0,
        diskLoaded: true
      }
      if (getServerUrl() === url) touchMemory(key, entry)
      return entry
    })()
    diskLoads.set(loadKey, promise)
    try {
      return await promise
    } finally {
      if (diskLoads.get(loadKey) === promise) diskLoads.delete(loadKey)
    }
  }

  function invalidate(pid, cid) {
    const url = getServerUrl()
    const normalizedCid = cid || 'main'
    const key = cacheKey(pid, normalizedCid)
    const timer = persistTimers.get(key)
    if (timer) {
      clearTimeout(timer)
      persistTimers.delete(key)
    }
    memory.delete(key)
    if (url) {
      transport({
        historyCache: 'delete',
        url,
        projectId: pid,
        chatId: normalizedCid
      }).catch(() => {})
    }
  }

  function apply(pid, cid, response, { reset: forceReset = false, immediate = false, streaming = false } = {}) {
    const url = getServerUrl()
    const normalizedCid = cid || 'main'
    if (!url || !pid) return { entry: null, changed: false }
    const key = cacheKey(pid, normalizedCid)
    let entry = memory.get(key)
    if (!entry || entry.serverUrl !== url) {
      entry = { serverUrl: url, lastSeq: 0, events: [], version: 0, diskLoaded: true }
    }
    let changed = false
    let seqChanged = false
    if (Array.isArray(response)) {
      const nextSeq = maxEventSeq(response)
      if (
        forceReset ||
        response.length !== entry.events.length ||
        nextSeq !== entry.lastSeq ||
        JSON.stringify(response) !== JSON.stringify(entry.events)
      ) {
        entry.events = response
        entry.lastSeq = nextSeq
        entry.version++
        changed = true
        seqChanged = true
      }
    } else if (response && typeof response === 'object' && Array.isArray(response.events)) {
      if (forceReset) {
        const merged = mergeHistoryEvents([], response.events)
        entry.events = merged.events
        const nextSeq = Math.max(Number(response.lastSeq) || 0, maxEventSeq(entry.events))
        entry.lastSeq = nextSeq
        entry.version++
        changed = true
        seqChanged = true
      } else {
        const merged = mergeHistoryEvents(entry.events, response.events)
        if (merged.changed) {
          entry.events = merged.events
          entry.version++
          changed = true
        }
        const nextSeq = Math.max(entry.lastSeq, Number(response.lastSeq) || 0, maxEventSeq(entry.events))
        if (nextSeq !== entry.lastSeq) {
          entry.lastSeq = nextSeq
          seqChanged = true
        }
      }
    }
    entry.diskLoaded = true
    touchMemory(key, entry)
    if (changed || seqChanged) schedulePersist(pid, normalizedCid, entry, immediate, streaming ? 3000 : 400)
    return { entry, changed }
  }

  return { reset, clearDisk, getMemory, load, apply, invalidate }
}
