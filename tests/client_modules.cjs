// Run the browser's import graph in each isolated VM, with the test's document and fetch.
// Node requires this switch for SourceTextModule; keep the three public test commands unchanged.
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
if (!vm.SourceTextModule) {
  const child = require("node:child_process").spawnSync(process.execPath,
    ["--experimental-vm-modules", ...process.argv.slice(1)], {stdio:"inherit"});
  if (child.error) throw child.error;
  process.exit(child.status ?? 1);
}
const root = path.resolve(__dirname, "../src/agent_matrix/app");
const shell = fs.readFileSync(path.join(root, "xinxiang.html"), "utf8");
const ui = path.join(root, "ui");
const files = new Map(fs.readdirSync(ui).map(name => [name, fs.readFileSync(path.join(ui, name), "utf8")]));
const html = [shell, ...files.values()].join("\n");

async function loadClient(context, data, {live=false, start=true, page=""}={}) {
  context.XINXIANG_BOOT = {data:JSON.parse(JSON.stringify(data)), token:"", page};
  const modules = new Map();
  function load(name) {
    if (modules.has(name)) return modules.get(name);
    let source = files.get(name);
    if (!source) throw new Error("Missing UI module: " + name);
    // Expose private bindings only in this VM for the existing white-box checks and stubs.
    source = source.replace(/^export \{[^}]*\};$/gm, "")
      .replace(/^(?=(?:const|let|(?:async )?function) [\w$])/gm, "export ");
    source += "\nexport function __setBinding(name, value) { eval(name + ' = value'); }";
    if (name === "core.js" && live) source = source.replace("const LIVE = !D;", "const LIVE = true;");
    if (name === "main.js" && !start) source = source.replace(/^startApp\(\);$/m, "");
    const module = new vm.SourceTextModule(source, {context, identifier:name});
    modules.set(name,module);
    return module;
  }
  const entry = load("main.js");
  await entry.link(specifier => load(specifier.replace(/^\.\//, "")));
  await entry.evaluate();
  for (const mod of modules.values()) {
    for (const name of Object.keys(mod.namespace)) {
      if (name === "__setBinding") continue;
      Object.defineProperty(context, name, {
        configurable:true, get:() => mod.namespace[name], set:v => mod.namespace.__setBinding(name, v)
      });
    }
  }
  if (!start) context.render();
}
module.exports = {html, loadClient};
