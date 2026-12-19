import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'path'

/**
 * Production build of the embed page (embed.html -> src/embed-main.ts),
 * run after the main build by `yarn build`.
 *
 * A build of its own, so the embed shares no chunk with the app: the app's
 * manual chunks (vendor-firebase, admin, content) would otherwise be
 * preloaded by the embed page, and the app's build stays exactly as it was.
 * Output goes into the same dist/ (not emptied) under assets/embed-*, which
 * nginx serves as static files; dist/embed.html is served by Django at
 * /embed/<public_id>/ (purplex/embed/views.py).
 */
export default defineConfig({
  plugins: [vue()],
  // public/ is copied by the main build.
  publicDir: false,
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: false,
    chunkSizeWarningLimit: 300,
    rollupOptions: {
      input: {
        embed: path.resolve(__dirname, 'embed.html'),
      },
      output: {
        entryFileNames: 'assets/embed-[name]-[hash].js',
        chunkFileNames: 'assets/embed-[name]-[hash].js',
        assetFileNames: 'assets/embed-[name]-[hash][extname]',
      },
    },
    terserOptions: {
      compress: {
        drop_console: true,
        drop_debugger: true,
        pure_funcs: ['console.log', 'console.info'],
        passes: 2,
      },
      format: {
        comments: false,
      },
    },
    minify: 'terser',
    sourcemap: process.env.NODE_ENV === 'development',
    assetsInlineLimit: 4096,
    cssCodeSplit: true,
    target: 'es2018',
  },
  define: {
    __VUE_PROD_DEVTOOLS__: false,
  },
})
