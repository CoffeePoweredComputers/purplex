/**
 * Entry of the embed page (/embed/<public_id>/, embed.html).
 *
 * Deliberately separate from main.ts: no Firebase, router, Vuex or site
 * chrome. The visitor's only credential is the embed token, attached to
 * every API call and to the SSE token request by the embed session.
 * The theme follows the host (`?theme=`) or the visitor's system, never the
 * choice saved by the app; the frame height comes from `?height=`
 * (embedLayout.ts).
 */
import { createApp } from 'vue'
import './style.css'
import { i18n } from './i18n'
import embedMessages from './i18n/locales/en/embed.json'
import { setSSETokenSource } from './services/sseTokenSource'
import { setPageTheme } from './composables/useTheme'
import EmbedApp from './embed/EmbedApp.vue'
import { frameHeightFromSearch, themeFromSearch } from './embed/embedLayout'
import { createEmbedSession } from './embed/embedSession'

/** The public id from /embed/<public_id>/. */
function publicIdFromPath(pathname: string): string {
  const match = /^\/embed\/([^/]+)\/?$/.exec(pathname)
  return match ? decodeURIComponent(match[1]) : ''
}

// Strings only the embed uses, kept out of the main bundle.
i18n.global.mergeLocaleMessage('en', embedMessages)

setPageTheme(themeFromSearch(window.location.search) ?? 'auto')

const session = createEmbedSession({ publicId: publicIdFromPath(window.location.pathname) })
session.install()
setSSETokenSource(session.sseToken)

createApp(EmbedApp, {
  session,
  frameHeight: frameHeightFromSearch(window.location.search),
})
  .use(i18n)
  .mount('#embed-app')
