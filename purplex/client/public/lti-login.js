/*
 * The LTI login page (purplex/embed/lti_views.py: lti_login), inside the
 * course page's frame. It has the platform keep the login state in its own
 * storage, which needs no cookie, and then goes to the platform, which sends
 * the browser back with the launch. The embed page reads the state back
 * (src/embed/ltiPlatformStorage.ts, which also explains the messages).
 *
 * It never gets stuck: with no storage frame, no answer or an error, it goes
 * on, and the cookie set with this page may still do.
 *
 * Plain script, no imports: the page has nothing else, so that it is quick
 * and its Content-Security-Policy can forbid everything else.
 */
(function () {
  'use strict'

  const login = document.currentScript.dataset
  // When to (re)send, in ms: the storage frame may load after this page, and
  // a message sent before it listens is lost. Few, because Canvas counts
  // every one against the little storage it gives a tool.
  const SEND_AT = [0, 250, 750, 1750]
  const GIVE_UP_AT = 3000
  const messageId = login.storageKey + '-put'
  let gone = false

  function goToPlatform() {
    if (!gone) {
      gone = true
      window.location.replace(login.authorizeUrl)
    }
  }

  /** The platform's frame, or every frame it can be when it is not reachable
   *  by name: only one at the platform's origin gets the message. Never the
   *  course page, which may be on that origin and keep another store. */
  function storageWindows() {
    if (login.storageTarget === '_parent') {
      return [window.parent]
    }
    try {
      const named = window.parent.frames[login.storageTarget]
      if (named) {
        return [named]
      }
    } catch (error) {
      // Not reachable by name from another origin.
    }
    const windows = []
    for (let i = 0; i < window.parent.length; i += 1) {
      if (window.parent[i] !== window) {
        windows.push(window.parent[i])
      }
    }
    return windows
  }

  function send() {
    if (gone) {
      return
    }
    storageWindows().forEach(function (target) {
      target.postMessage(
        {
          subject: 'lti.put_data',
          message_id: messageId,
          key: login.storageKey,
          value: login.state,
        },
        login.platformOrigin
      )
    })
  }

  if (!login.storageTarget || window.parent === window) {
    goToPlatform()
    return
  }

  window.addEventListener('message', function (event) {
    const message = event.data
    if (
      event.origin === login.platformOrigin &&
      typeof message === 'object' &&
      message !== null &&
      message.message_id === messageId
    ) {
      goToPlatform()
    }
  })
  SEND_AT.forEach(function (ms) {
    window.setTimeout(send, ms)
  })
  window.setTimeout(goToPlatform, GIVE_UP_AT)
})()
