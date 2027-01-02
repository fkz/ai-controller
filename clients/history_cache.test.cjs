const test = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const source = fs.readFileSync(__dirname + '/ui/history_cache.js', 'utf8')

function load() {
  const ctx = vm.createContext({ Map, Set, Array, Number, Math, Object, String, Boolean, JSON, setTimeout, clearTimeout })
  vm.runInContext(source, ctx)
  return ctx
}

const plain = v => JSON.parse(JSON.stringify(v))

test('mergeHistoryEvents deduplicates by seq and coalesces adjacent text and terminal deltas', () => {
  const { mergeHistoryEvents } = load()
  const base = [
    { seq: 1, time: 10, event: { role: 'user', text: 'Hi' } },
    { seq: 2, time: 11, event: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'Hal' } } }
  ]
  const incoming = [
    { seq: 2, time: 11, event: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'DUPLICATE' } } },
    { seq: 3, time: 12, event: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'lo!' } } },
    { seq: 4, time: 13, event: { sessionUpdate: 'tool_call_update', toolCallId: 't1', _meta: { terminal_output_delta: { data: 'a' } } } },
    { seq: 5, time: 14, event: { sessionUpdate: 'tool_call_update', toolCallId: 't1', _meta: { terminal_output_delta: { data: 'b' } } } }
  ]
  const { events, changed } = mergeHistoryEvents(base, incoming)
  assert.equal(changed, true)
  assert.equal(base[1].event.content.text, 'Hal') // original not mutated
  assert.equal(events.length, 3)
  assert.equal(events[1].seq, 3)
  assert.equal(events[1].time, 11)
  assert.equal(events[1].event.content.text, 'Hallo!')
  assert.equal(events[2].seq, 5)
  assert.equal(events[2].event._meta.terminal_output_delta.data, 'ab')
})

test('createHistoryCache loads from disk, applies compact deltas, persists and clears', async () => {
  const { createHistoryCache } = load()
  const disk = new Map()
  const calls = []
  let url = 'https://controller.example'
  const key = (u, p, c) => u + '|' + p + '|' + c

  const cache = createHistoryCache({
    transport: async input => {
      calls.push(input)
      if (input.historyCache === 'get') return disk.get(key(input.url, input.projectId, input.chatId)) ?? null
      if (input.historyCache === 'put') {
        disk.set(key(input.url, input.projectId, input.chatId), structuredClone(input.data))
        return { ok: true }
      }
      if (input.historyCache === 'delete') {
        disk.delete(key(input.url, input.projectId, input.chatId))
        return { ok: true }
      }
      if (input.historyCache === 'clear') {
        disk.clear()
        return { ok: true }
      }
      return null
    },
    getServerUrl: () => url
  })

  // Seed disk before load.
  disk.set(key(url, 'p1', 'main'), {
    v: 3,
    lastSeq: 5,
    events: [{ seq: 5, time: 100, event: { role: 'user', text: 'Cached' } }]
  })

  const loaded = await cache.load('p1', 'main')
  assert.equal(loaded.lastSeq, 5)
  assert.equal(loaded.events.length, 1)
  assert.equal(cache.getMemory('p1', 'main'), loaded)

  // Apply compact delta with immediate persist.
  const { entry, changed } = cache.apply('p1', 'main', {
    lastSeq: 8,
    events: [{ seq: 7, time: 101, event: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'Antwort' } } }]
  }, { immediate: true })
  assert.equal(changed, true)
  assert.equal(entry.lastSeq, 8)
  assert.equal(entry.events.length, 2)
  assert.equal(disk.get(key(url, 'p1', 'main')).lastSeq, 8)

  // Empty delta with higher lastSeq advances lastSeq without changing events ref.
  const prevEvents = entry.events
  const res2 = cache.apply('p1', 'main', { lastSeq: 10, events: [] }, { immediate: true })
  assert.equal(res2.changed, false)
  assert.equal(res2.entry.events, prevEvents)
  assert.equal(res2.entry.lastSeq, 10)
  assert.equal(disk.get(key(url, 'p1', 'main')).lastSeq, 10)

  // Clear disk wipes memory and disk.
  await cache.clearDisk()
  assert.equal(cache.getMemory('p1', 'main'), null)
  assert.equal(disk.size, 0)
  assert.deepEqual(plain(calls.at(-1)), { historyCache: 'clear' })
})

test('Android HistoryCache.mergeAndPut persists schema v3 matching history_cache.js', () => {
  const javaSrc = fs.readFileSync(__dirname + '/android/HistoryCache.java', 'utf8')
  assert.match(javaSrc, /entry\.put\("v",\s*3\)/)
  assert.match(javaSrc, /optInt\("v",\s*0\)\s*!=\s*3/)
  assert.doesNotMatch(javaSrc, /entry\.put\("v",\s*[12]\)/)
  assert.match(javaSrc, /MAX_ENTRY_BYTES\s*=\s*25\s*\*\s*1024\s*\*\s*1024/)
  assert.match(javaSrc, /MAX_BYTES\s*=\s*60L\s*\*\s*1024L\s*\*\s*1024L/)
})
