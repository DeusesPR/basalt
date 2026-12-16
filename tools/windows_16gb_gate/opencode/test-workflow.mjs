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
console.log("PASS provider and model isolation, role and tool guards, skill handoff, duplicate prevention")
