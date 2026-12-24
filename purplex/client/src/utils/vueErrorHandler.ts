import type { App } from 'vue'
import { log } from './logger'

/**
 * Report errors Vue catches in a render, lifecycle hook, watcher or event
 * handler, such as a translation that does not compile.
 *
 * Such an error leaves its component blank, so the log entry names the
 * component and what Vue was doing (in production `info` is a link to Vue's
 * error reference).
 */
export function installVueErrorHandler(app: App): void {
  app.config.errorHandler = (err, instance, info) => {
    const { name, __name } = instance?.$options ?? {}
    log.error(`Unhandled Vue error (${info})`, err, name ?? __name)
  }
}
