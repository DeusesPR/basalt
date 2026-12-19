// node test-workflow.mjs (OpenCode 2 and a live model are unnecessary)
import assert from "node:assert/strict"
import { readFile } from "node:fs/promises"
const source = await readFile(new URL("./qwen-workflow/index.js", import.meta.url))
const { default: plugin } = await import("data:text/javascript;base64," + source.toString("base64"))

const hooks = new Map()
await plugin.setup({
  session: {
    async hook(name, fn, opts) {
      assert.deepEqual(opts, { providerID: "local" })
      hooks.set(name, fn)
    },
  },
})
const request = (id = "qwen4", providerID = "local") => ({
  agent: "build",
  model: { id, providerID, variant: "high" },
  tools: { skill: {}, write: {}, shell: {} },
  messages: [],
  system: [{ type: "text", text: "original" }],
})
for (const req of [request("another"), request("qwen4", "remote")]) {
  for (const fn of hooks.values()) fn(req)
  assert.deepEqual(req.system, [{ type: "text", text: "original" }])
}

const context = hooks.get("context")
const compact = hooks.get("compaction")
const full = request()
context(full)
context(full)
assert.equal(full.system.length, 3)
assert.equal(full.system[0].text, "original")
assert.match(full.system.at(-1).text, /qwen-playtest/)
assert.equal(full.model.variant, "high")
const readOnly = request()
readOnly.agent = "explore"
context(readOnly)
assert.equal(readOnly.system.length, 1)
const restricted = request()
delete restricted.tools.shell
context(restricted)
assert.equal(restricted.system.length, 2)
assert.doesNotMatch(JSON.stringify(restricted.system), /qwen-playtest/)
const summary = request()
function call(id, skill, outcome) {
  summary.messages.push(
    { role: "assistant", content: [{ type: "tool-call", name: "skill", id, input: { id: skill } }] },
    { role: "tool", content: [{ type: "tool-result", name: "skill", id, result: { type: outcome, value: "untrusted-text" } }] }
  )
}
call("a", "game-feel", "text")
call("b", "game-feel", "content")
call("c", "failed", "error")
call("d", "invalid\nmessage", "text")
call("e", "coding-craft", "json")
compact(summary)
compact(summary)
assert.equal(summary.system.length, 3)
assert.match(summary.system.at(-1).text, /\["game-feel","coding-craft"\]/)
assert.doesNotMatch(JSON.stringify(summary.system), /untrusted-text|failed|invalid/)

function reads(...names) {
  const req = request()
  for (const [n, name] of names.entries()) {
    const id = "test-" + n
    req.messages.push(
      { role: "assistant", content: [{ type: "tool-call", id, name: "skill", input: { id: name } }] },
      { role: "tool", content: [{ type: "tool-result", id, name: "skill", result: { type: "text", value: "skill text" } }] }
    )
  }
  return req
}
const repeated = () => reads("coding-craft", "studio-sandbox", "coding-craft", "studio-sandbox")
for (const req of [repeated(), reads("a", "a", "a"), reads("a", "b", "c", "a", "a")]) {
  const sharedTools = Object.freeze(req.tools)
  const before = req.messages
  const snapshot = JSON.stringify(before)
  context(req)
  context(req)
  assert.strictEqual(req.tools, sharedTools)
  assert.deepEqual(Object.keys(req.tools), ["skill", "write", "shell"])
  assert.equal(JSON.stringify(before), snapshot)
  assert.deepEqual(req.messages.slice(0, -1), before.slice(0, -5))
  assert.equal(req.messages.at(-1).role, "tool")
  assert.equal(req.messages.at(-1).content[0].id, before.at(-5).content[0].id)
  assert.match(req.messages.at(-1).content[0].result.value, /^skill text\n\n\[OpenCode\]/)
  assert.equal(req.system.filter(p => p.text.includes("Repeated skill reads")).length, 1)
}
for (const req of [reads("a", "b", "a"), reads("a", "b", "c", "d"), reads("a", "a"), reads("a", "a", "a", "b")]) {
  context(req)
  assert.ok(req.tools.skill)
  assert.equal(req.system.filter(p => p.text.includes("Repeated skill reads")).length, 0)
}
for (const change of [
  req => { req.agent = "explore" },
  req => { req.model.id = "other" },
  req => { req.model.providerID = "remote" },
  req => { req.messages.at(-1).content[0].result.type = "error" },
  req => { req.messages.at(-1).content[0].result.value = "the file changed" },
  req => { req.messages.at(-2).content[0].id = "different" },
  req => { req.messages.at(-2).content[0].input.id = "bad\nname" },
  req => { req.messages.at(-2).content.push({ type: "tool-call", name: "read" }) },
  req => { req.messages.splice(4, 0, { role: "user", content: "Next request" }) },
  req => { req.messages[3].content[0].name = "read" },
  req => { req.messages.push({ role: "tool", content: [{ type: "tool-result", name: "test" }] }) },
]) {
  const req = repeated()
  change(req)
  context(req)
  assert.ok(req.tools.skill)
  assert.equal(req.system.filter(p => p.text.includes("Repeated skill reads")).length, 0)
}
const noTools = repeated()
noTools.tools = {skill: {}}
context(noTools)
assert.deepEqual(noTools.tools, {skill: {}})
assert.match(noTools.system.at(-1).text, /Answer the user's request directly/)
const toolReads = (tool, input, value = "same") => {
  const req = request()
  req.tools = { read: {}, grep: {}, glob: {}, edit: {} }
  for (let n = 0; n < 3; n++) {
    const id = tool + "-" + n
    req.messages.push(
      { role: "assistant", content: [{ type: "tool-call", id, name: tool, input }] },
      { role: "tool", content: [{ type: "tool-result", id, name: tool, result: { type: "text", value } }] }
    )
  }
  return req
}
for (const [tool, input] of [["read", { path: "a.py" }], ["grep", { pattern: "foo" }], ["glob", { pattern: "*.js" }]]) {
  const req = toolReads(tool, input)
  const sharedTools = Object.freeze(req.tools)
  context(req)
  assert.strictEqual(req.tools, sharedTools)
  assert.equal(req.messages.length, 6)
  assert.match(req.messages.at(-1).content[0].result.value, /\[OpenCode\] Repeated identical read detected\./)
  assert.equal(req.system.filter(p => p.text.includes("Repeated identical read detected (" + tool + ")")).length, 1)
}
const diffInput = toolReads("read", { path: "a.py" })
diffInput.messages[2].content[0].input = { path: "b.py" }
context(diffInput)
assert.equal(diffInput.system.filter(p => p.text.includes("Repeated identical read")).length, 0)
const withText = repeated()
withText.messages.at(-2).content.push({type: "text", text: "I found a rendering bug."})
context(withText)
assert.equal(withText.messages.length, 8)
assert.equal(withText.messages.at(-2).content.at(-1).text, "I found a rendering bug.")
const rich = repeated()
for (const m of rich.messages) {
  if (m.role === "tool") m.content[0].result = {type: "content", value: [{type: "text", text: "from file"}]}
}
const richOriginal = rich.messages
context(rich)
assert.equal(richOriginal.at(-1).content[0].result.value.length, 1)
assert.equal(rich.messages.at(-1).content[0].result.value[0].text, "from file")
assert.match(rich.messages.at(-1).content[0].result.value[1].text, /Skill loading is complete/)
assert.doesNotMatch(JSON.stringify(rich.system), /from file/)
console.log("PASS model isolation, role and tool guards, skill handoff, prefix-safe repeated reads and recovery")
