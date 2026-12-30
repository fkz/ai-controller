'use strict'

function _truncateText(text, maxLen) {
  const s = String(text || '').trim()
  if (s.length <= maxLen) return s
  let cut = s.slice(0, maxLen - 1)
  const space = cut.lastIndexOf(' ')
  if (space >= maxLen - 24) cut = cut.slice(0, space)
  return cut.replace(/[ ,;:-]+$/, '') + '…'
}

function _cleanNotificationLines(text, maxLines = 4) {
  return String(text || '')
    .split(/\r?\n/)
    .map(l => l.replace(/[ \t]+/g, ' ').trim())
    .filter(Boolean)
    .slice(0, maxLines)
    .join('\n')
}

function _firstLine(text) {
  return String(text || '')
    .split(/\r?\n/)
    .map(l => l.replace(/[ \t]+/g, ' ').trim())
    .find(Boolean) || ''
}

function describeQuestionNotification(question) {
  const actions = []
  if (!question || typeof question !== 'object') {
    return { body: 'Rückfrage offen', actions }
  }
  const qid = typeof question.id === 'string' && question.id ? question.id : ''

  if (question.secretRequest && typeof question.secretRequest === 'object') {
    const req = question.secretRequest
    const name = String(req.name || '').trim()
    const why = _cleanNotificationLines(req.reason || '', 2)
    const body = name
      ? 'Secret „' + name + '“ angefragt' + (why ? ': ' + _truncateText(why, 200) : '')
      : 'Secret-Freigabe erforderlich'
    if (qid) {
      if (req.exists && name && req.supportsDuration) {
        actions.push({
          id: 'grant',
          label: 'Chat · 1 Std.',
          type: 'answer',
          questionId: qid,
          action: 'accept',
          content: { mode: 'grant_existing', name, scope: 'chat', durationMinutes: 60 }
        })
      }
      actions.push({
        id: 'cancel',
        label: 'Ablehnen',
        type: 'answer',
        questionId: qid,
        action: 'cancel',
        content: {}
      })
    }
    return { body, actions }
  }

  if (question.scriptRequest && typeof question.scriptRequest === 'object') {
    const req = question.scriptRequest
    const name = String(req.name || '').trim()
    const why = _cleanNotificationLines(req.reason || '', 2)
    const body = name
      ? 'Skript „' + name + '“ ausführen' + (why ? ': ' + _truncateText(why, 200) : '')
      : 'Skript-Freigabe erforderlich'
    if (qid) {
      actions.push({
        id: 'run',
        label: 'Ausführen',
        type: 'answer',
        questionId: qid,
        action: 'accept',
        content: { autoApprove: false, scope: 'once' }
      })
      if (req.supportsDuration && req.supportsExact) actions.push({
        id: 'run_chat',
        label: 'Chat · exakt · 1 Std.',
        type: 'answer',
        questionId: qid,
        action: 'accept',
        content: { autoApprove: true, scope: 'chat', exact: true, durationMinutes: 60 }
      })
      actions.push({
        id: 'cancel',
        label: 'Ablehnen',
        type: 'answer',
        questionId: qid,
        action: 'cancel',
        content: {}
      })
    }
    return { body, actions }
  }

  if (question.permission) {
    const field = question.fields?.permission
    const summary = (typeof question.permissionSummary === 'string' && question.permissionSummary.trim())
      || _firstLine(field?.title || '')
    const body = summary ? 'Freigabe: ' + _truncateText(summary, 220) : 'Freigabe erforderlich'
    const oneOf = Array.isArray(field?.oneOf) ? field.oneOf : []
    if (qid && oneOf.length) {
      const once = oneOf.find(o => /einmal/i.test(o.title || '')) || oneOf[0]
      const task = oneOf.find(o => /auftrag/i.test(o.title || ''))
      const always = oneOf.find(o => /dauerhaft/i.test(o.title || ''))
      if (once && typeof once.const === 'string') {
        actions.push({
          id: 'opt_0',
          label: 'Einmal erlauben',
          type: 'answer',
          questionId: qid,
          action: 'accept',
          content: { permission: once.const }
        })
      }
      if (task && typeof task.const === 'string' && task.const !== once?.const) {
        actions.push({
          id: 'opt_1',
          label: 'Für Auftrag',
          type: 'answer',
          questionId: qid,
          action: 'accept',
          content: { permission: task.const }
        })
      } else if (always && typeof always.const === 'string' && always.const !== once?.const) {
        actions.push({
          id: 'opt_1',
          label: 'Dauerhaft',
          type: 'answer',
          questionId: qid,
          action: 'accept',
          content: { permission: always.const }
        })
      }
      actions.push({
        id: 'cancel',
        label: 'Ablehnen',
        type: 'answer',
        questionId: qid,
        action: 'cancel',
        content: {}
      })
    }
    return { body, actions }
  }

  const entries = Object.entries(question.fields || {})
  const mainFields = entries.filter(([, f]) => f && f._meta?.codex?.role !== 'user_note')
  if (!mainFields.length) {
    return { body: 'Rückfrage offen', actions }
  }

  if (mainFields.length === 1) {
    const [fieldKey, field] = mainFields[0]
    const hasNote = entries.some(
      ([, f]) => f?._meta?.codex?.role === 'user_note' && f?._meta?.codex?.questionId === fieldKey
    )
    const oneOf = Array.isArray(field.oneOf) ? field.oneOf : []
    const directOptions = oneOf.filter(
      o => o && typeof o.const === 'string' && !(hasNote && o.const === 'None of the above')
    )
    const questionText = _truncateText(_cleanNotificationLines(field.title || fieldKey, 3), 200)
    if (directOptions.length >= 1 && directOptions.length <= 3) {
      const details = []
      let needsDetail = false
      for (let i = 0; i < directOptions.length; i++) {
        const opt = directOptions[i]
        const fullTitle = String(opt.title || opt.const).replace(/\s+/g, ' ').trim()
        const label = _truncateText(fullTitle, 32)
        if (label !== fullTitle || opt.description) needsDetail = true
        details.push('• ' + fullTitle + (opt.description ? ' – ' + String(opt.description).replace(/\s+/g, ' ').trim() : ''))
        if (qid) {
          actions.push({
            id: 'opt_' + i,
            label,
            type: 'answer',
            questionId: qid,
            action: 'accept',
            content: { [fieldKey]: opt.const }
          })
        }
      }
      const body = needsDetail
        ? _truncateText(questionText + '\n' + details.join('\n'), 360)
        : questionText
      return { body, actions }
    }
    if (directOptions.length > 3) {
      const names = directOptions.map(o => String(o.title || o.const).replace(/\s+/g, ' ').trim()).join(', ')
      return {
        body: _truncateText(questionText + '\nOptionen: ' + names, 320),
        actions
      }
    }
    return { body: questionText || 'Rückfrage offen', actions }
  }

  const firstTitle = _cleanNotificationLines(mainFields[0][1].title || mainFields[0][0], 2)
  return {
    body: _truncateText('Rückfrage (' + mainFields.length + ' Fragen): ' + firstTitle, 240),
    actions
  }
}

function collectAttention(projects, activeActions) {
  const result = new Map()
  for (const p of projects || []) {
    for (const c of p.chats || [{ id: 'main', name: 'Hauptchat' }]) {
      if (c.archived) continue
      const key = p.id + '/' + c.id
      const progress = c.progress
      const active = Boolean(progress || activeActions?.has(key))
      const unread = !active && !c.quotaResume && !c.savedForLater && Boolean(c.completedAt) && c.readThrough !== c.completedAt
      let attentionKey = '', reason = '', actions = []
      if (progress?.question) {
        attentionKey = 'q:' + (progress.question.id || 'open')
        const info = describeQuestionNotification(progress.question)
        reason = info.body
        actions = info.actions
      } else if (unread) {
        attentionKey = 'c:' + c.completedAt
        const preview = typeof c.lastReplyPreview === 'string' ? c.lastReplyPreview.trim() : ''
        reason = preview ? _truncateText(preview, 280) : 'Antwort fertig'
        actions = [{ id: 'read', label: 'Als gelesen', type: 'read', completedAt: c.completedAt }]
      }
      if (attentionKey) {
        result.set(key, {
          key,
          projectId: p.id,
          chatId: c.id,
          projectName: p.name,
          chatName: c.name,
          title: c.name + ' · ' + p.name,
          reason,
          actions,
          attentionKey
        })
      }
    }
  }
  return result
}

function attentionDiff(previous, next) {
  const added = [], cleared = []
  for (const [key, item] of next) {
    if (previous.get(key)?.attentionKey !== item.attentionKey) added.push(item)
  }
  for (const key of previous.keys()) {
    if (!next.has(key)) cleared.push(key)
  }
  return { added, cleared }
}

function createNotifier({ $, transport, request, isDesktop, isAndroid, storage, getConfig, onOpenChat, onRefresh }) {
  let seen = null
  let pushInfo = null
  let pendingOpen = null
  const isDesktopEnabled = () => {
    try { return storage.getItem('desktopNotifications') !== 'off' }
    catch { return true }
  }
  const setDesktopEnabled = value => {
    try { storage.setItem('desktopNotifications', value ? 'on' : 'off') } catch {}
  }

  function requestLatestCompletion() {
    pendingOpen = { latestCompletion: true }
  }

  function tryOpenPending(projects, actions) {
    if (pendingOpen?.latestCompletion) {
      // A fallback push has no chat ID. Resolve once against a fresh list.
      pendingOpen = null
      let latest = null
      for (const item of collectAttention(projects, actions).values()) {
        if (!item.attentionKey.startsWith('c:')) continue
        if (!latest || Number(item.attentionKey.slice(2)) > Number(latest.attentionKey.slice(2))) latest = item
      }
      if (!latest) return false
      onOpenChat(latest.projectId, latest.chatId)
      return true
    }
    if (!pendingOpen) return false
    const { projectId, chatId } = pendingOpen
    const p = (projects || []).find(item => item.id === projectId)
    if (!p || (chatId !== 'main' && !p.chats?.some(c => c.id === chatId))) return false
    pendingOpen = null
    onOpenChat(projectId, chatId)
    return true
  }

  function requestOpenChat(projectId, chatId, projects) {
    if (!projectId) return
    pendingOpen = { projectId, chatId: chatId || 'main' }
    return tryOpenPending(projects)
  }

  async function handleNotificationAction(payload) {
    if (!payload || !getConfig()) return
    const projectId = payload.projectId
    const chatId = payload.chatId || 'main'
    const action = payload.action
    if (!projectId || !action) return
    const key = projectId + '/' + chatId
    if (isDesktop) transport({ clearNotification: key }).catch(() => {})
    try {
      if (action.type === 'answer') {
        await request('/' + projectId + '/answer', {
          id: action.questionId,
          chatId,
          action: action.action,
          content: action.content || {}
        })
      } else if (action.type === 'read') {
        await request('/' + projectId + '/read', {
          chatId,
          completedAt: action.completedAt
        })
      }
    } catch (e) {
      const msg = String(e?.message || '')
      if (action.type === 'answer' && !/\bHTTP 409\b/.test(msg)) {
        onOpenChat(projectId, chatId)
      }
    } finally {
      onRefresh?.()
    }
  }

  function reset() {
    seen = null
    if (isDesktop) transport({ clearNotification: true }).catch(() => {})
  }

  function sync(projects, { seed = false, current, chatId, viewingChat = false, actions } = {}) {
    if (isDesktop) {
      const next = collectAttention(projects, actions)
      if (seed || seen === null) {
        seen = next
        if (seed) transport({ clearNotification: true }).catch(() => {})
      } else {
        const { added, cleared } = attentionDiff(seen, next)
        seen = next
        for (const key of cleared) transport({ clearNotification: key }).catch(() => {})
        if (isDesktopEnabled()) {
          for (const item of added) {
            const viewing = Boolean(viewingChat && item.projectId === current && item.chatId === chatId)
            transport({
              notify: {
                key: item.key,
                projectId: item.projectId,
                chatId: item.chatId,
                title: item.title,
                body: item.reason,
                actions: item.actions,
                viewing
              }
            }).catch(() => {})
          }
        }
      }
    } else if (isAndroid) {
      transport({
        pushSync: {
          projects,
          activeProject: viewingChat ? current || null : null,
          activeChat: viewingChat && current ? chatId || 'main' : null
        }
      }).catch(() => {})
    }
    tryOpenPending(projects, actions)
  }

  function activeChanged(projectId, chatId, viewingChat) {
    if (isDesktop && projectId && viewingChat) {
      transport({ clearNotification: projectId + '/' + (chatId || 'main') }).catch(() => {})
    } else if (isAndroid) {
      transport({
        pushActive: {
          projectId: viewingChat ? projectId || null : null,
          chatId: viewingChat && projectId ? chatId || 'main' : null
        }
      }).catch(() => {})
    }
  }

  function renderAndroidPush() {
    const info = pushInfo
    if (!info) return
    const select = $('pushDistributor')
    const list = info.distributors || []
    const signature = JSON.stringify(list)
    if (select.dataset.list !== signature) {
      select.dataset.list = signature
      select.replaceChildren(...list.map(d => new Option(d.label || d.package, d.package)))
    }
    if (info.distributor && list.some(d => d.package === info.distributor) && !select.dataset.touched) {
      select.value = info.distributor
    }
    $('pushDistributorField').hidden = !list.length
    const chosen = select.value || ''
    const currentDist = list.find(d => d.package === info.distributor)
    const distLabel = currentDist ? currentDist.label : info.distributor
    const switching = Boolean(info.enabled && chosen && chosen !== info.distributor)
    let status = 'Deaktiviert'
    if (!list.length && !info.enabled) {
      status = 'Kein UnifiedPush-Distributor gefunden'
    } else if (info.enabled) {
      if (info.state === 'registered') status = 'Aktiv über ' + (distLabel || 'UnifiedPush')
      else if (info.state === 'registering') status = 'Registrierung läuft …'
      else if (info.state === 'error') status = 'Fehler bei der Registrierung'
      else status = 'Warte auf Distributor …'
    }
    $('pushStatus').textContent = status
    $('pushProblem').textContent = info.error || ''
    $('pushProblem').hidden = !info.error
    $('pushToggle').disabled = !info.enabled && !list.length
    $('pushToggle').textContent = switching ? 'Distributor wechseln' : info.enabled ? 'Deaktivieren' : 'Aktivieren'
    $('pushToggle').className = (!info.enabled || switching) ? 'primary' : ''
    $('pushTest').hidden = !(info.enabled && info.state === 'registered' && info.token)
  }

  async function refreshSettings() {
    if (isDesktop) {
      $('desktopNotify').hidden = false
      $('androidNotify').hidden = true
      $('desktopNotifyEnabled').checked = isDesktopEnabled()
      try {
        const support = await transport({ notificationSupport: true })
        const ok = support?.supported !== false
        $('desktopNotifyEnabled').disabled = !ok
        $('desktopNotifyTest').disabled = !ok
        $('desktopNotifyStatus').textContent = ok
          ? (isDesktopEnabled() ? 'Aktiv (wenn die App läuft).' : 'Deaktiviert.')
          : 'Desktop-Benachrichtigungen werden auf diesem System nicht unterstützt.'
      } catch {
        $('desktopNotifyStatus').textContent = isDesktopEnabled() ? 'Aktiv.' : 'Deaktiviert.'
      }
      return
    }
    if (isAndroid) {
      $('desktopNotify').hidden = true
      $('androidNotify').hidden = false
      try {
        pushInfo = await transport({ pushStatus: true })
        if (pushInfo?.enabled && pushInfo.token && getConfig()) {
          try {
            const remote = await request('/push?token=' + encodeURIComponent(pushInfo.token))
            if (remote && remote.registered === false && pushInfo.state === 'registered') {
              pushInfo.state = 'registering'
            }
          } catch {}
        }
        renderAndroidPush()
      } catch (e) {
        $('pushStatus').textContent = 'Status nicht verfügbar'
        $('pushProblem').textContent = e.message
        $('pushProblem').hidden = false
      }
      return
    }
    $('desktopNotify').hidden = true
    $('androidNotify').hidden = true
  }

  function bindSettings() {
    if (isDesktop) {
      $('desktopNotifyEnabled').onchange = () => {
        const on = $('desktopNotifyEnabled').checked
        setDesktopEnabled(on)
        if (!on) transport({ clearNotification: true }).catch(() => {})
        $('desktopNotifyStatus').textContent = on ? 'Aktiv (wenn die App läuft).' : 'Deaktiviert.'
      }
      $('desktopNotifyTest').onclick = async () => {
        $('desktopNotifyTest').disabled = true
        try {
          const res = await transport({
            notify: {
              key: 'test',
              title: 'Controller',
              body: 'Desktop-Benachrichtigungen funktionieren.',
              force: true
            }
          })
          $('desktopNotifyStatus').textContent = res?.shown === false
            ? 'Benachrichtigung konnte nicht angezeigt werden.'
            : 'Test-Benachrichtigung gesendet.'
        } catch (e) {
          $('desktopNotifyStatus').textContent = e.message
        } finally {
          $('desktopNotifyTest').disabled = false
        }
      }
    }
    if (isAndroid) {
      $('pushDistributor').onchange = () => {
        $('pushDistributor').dataset.touched = '1'
        renderAndroidPush()
      }
      $('pushToggle').onclick = async () => {
        const toggle = $('pushToggle')
        const select = $('pushDistributor')
        const chosen = select.value || ''
        const switching = Boolean(pushInfo?.enabled && chosen && chosen !== pushInfo.distributor)
        toggle.disabled = true
        $('pushProblem').hidden = true
        try {
          if (pushInfo?.enabled && !switching) {
            pushInfo = await transport({ pushDisable: true })
          } else {
            pushInfo = await transport({ pushEnable: chosen })
          }
          delete select.dataset.touched
          renderAndroidPush()
        } catch (e) {
          $('pushProblem').textContent = e.message
          $('pushProblem').hidden = false
        } finally {
          toggle.disabled = !pushInfo?.enabled && !(pushInfo?.distributors?.length)
        }
      }
      $('pushTest').onclick = async () => {
        const button = $('pushTest')
        button.disabled = true
        $('pushProblem').hidden = true
        try {
          await request('/push', { action: 'test', token: pushInfo?.token })
          $('pushStatus').textContent = 'Test-Benachrichtigung über UnifiedPush gesendet.'
        } catch (e) {
          $('pushProblem').textContent = e.message
          $('pushProblem').hidden = false
        } finally {
          button.disabled = false
        }
      }
    }
  }

  return { sync, activeChanged, reset, requestLatestCompletion, requestOpenChat, handleNotificationAction, refreshSettings, bindSettings }
}
