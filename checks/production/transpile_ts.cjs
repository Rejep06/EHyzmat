const fs = require('node:fs')
const path = require('node:path')
const ts = require(path.join(process.env.HYZMAT_GLOBAL_NODE_MODULES, 'typescript'))
function walk(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap(item => {
    const full = path.join(dir, item.name)
    return item.isDirectory() ? walk(full) : /\.tsx?$/.test(item.name) && !/\.d\.ts$/.test(item.name) ? [full] : []
  })
}
const files = [...walk('admin/src'), ...walk('admin/tests'), ...walk('integrations'),
  'admin/vite.config.ts', 'admin/playwright.config.ts']

let errors = 0
for (const file of files) {
  const result = ts.transpileModule(fs.readFileSync(file, 'utf8'), { fileName: file,
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX },
    reportDiagnostics: true })
  for (const diagnostic of result.diagnostics ?? []) if (diagnostic.category === ts.DiagnosticCategory.Error) {
    console.error(file, ts.flattenDiagnosticMessageText(diagnostic.messageText, '\n')); errors++
  }
}
if (errors) process.exit(1)
console.log(`${files.length} TS/TSX files transpiled without syntax diagnostics. NOT a React build or complete typecheck.`)
