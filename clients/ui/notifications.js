'use strict'

function collectAttention(projects, activeActions) {
  const result = new Map()
  for (const p of projects || []) {
    for (const c of p.chats || [{ id: 'main', name: 'Hauptchat' }]) {
      if (c.archived) continue
      const key = p.id + '/' + c.id
      const progress = c.progress
      const active = Boolean(progress || activeActions?.has(key))
      const unread = !active && !c.savedForLater && Boolean(c.completedAt) && c.readThrough !== c.completedAt
      let attentionKey = '', reason = ''
      if (progress?.question) {
        attentionKey = 'q:' + (progress.question.id || 'open')
        reason = progress.question.permission ? 'Freigabe erforderlich' : 'Rückfrage offen'
      } else if (unread) {
        attentionKey = 'c:' + c.completedAt
        reason = 'Antwort fertig'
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

function createNotifier({ $, transport, request, isDesktop, isAndroid, storage, getConfig, onOpenChat }) {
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

  function tryOpenPending(projects) {
    if (!pendingOpen) return false
    const { projectId, chatId } = pendingOpen
    const p = (projects || []).find(item => item.id === projectId)
    if (!p) return false
    pendingOpen = null
    const targetChat = (p.chats || []).some(c => c.id === chatId) ? chatId : 'main'
    onOpenChat(projectId, targetChat)
    return true
  }

  function requestOpenChat(projectId, chatId, projects) {
    if (!projectId) return
    pendingOpen = { projectId, chatId: chatId || 'main' }
    tryOpenPending(projects)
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
    if (seed && isAndroid) {
      transport({ takePendingChat: true }).then(target => {
        if (target?.projectId) requestOpenChat(target.projectId, target.chatId, projects)
      }).catch(() => {})
    } else {
      tryOpenPending(projects)
    }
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
              title: 'AI Controller',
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

  return { sync, activeChanged, reset, requestOpenChat, refreshSettings, bindSettings }
}
