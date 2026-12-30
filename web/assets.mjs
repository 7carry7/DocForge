import { copyFileSync, mkdirSync, readdirSync } from 'node:fs'
mkdirSync('public/cmaps', { recursive: true })
for (const name of readdirSync('node_modules/pdfjs-dist/cmaps')) {
  copyFileSync('node_modules/pdfjs-dist/cmaps/' + name, 'public/cmaps/' + name)
}
