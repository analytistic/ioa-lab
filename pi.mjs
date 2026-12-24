import { Agent } from "@earendil-works/pi-agent-core";
import { streamSimple } from "@earendil-works/pi-ai/api/openai-completions";
import { readFileSync, writeFileSync } from "node:fs";
const { messages, modelId, baseUrl, options: generation = {} } = JSON.parse(readFileSync(0, "utf8"));
const model = {
  id: modelId,
  name: modelId,
  api: "openai-completions",
  provider: "openai-compatible",
  baseUrl,
  reasoning: false,
  input: ["text"],
  contextWindow: 64000,
  maxTokens: 16384,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  compat: {
    supportsStore: false,
    supportsReasoningEffort: false,
    maxTokensField: "max_tokens",
  },
};
const history = messages
  .slice(1, -1)
  .map(({ role, content }, timestamp) =>
    role === "user"
      ? { role, content, timestamp }
      : {
          role,
          content: [{ type: "text", text: content }],
          timestamp,
          api: model.api,
          usage: {
            input: 0,
            output: 0,
            cacheRead: 0,
            cacheWrite: 0,
            totalTokens: 0,
            cost: {},
          },
          provider: model.provider,
          model: model.id,
          stopReason: "stop",
        },
  );
import { execFileSync } from "node:child_process";
// Pi parses the SSE stream. Buffer one turn using the system TLS transport.
async function transport(url, options) {
  if (String(url) !== baseUrl + "/chat/completions")
    throw Error("Unexpected endpoint");
  let data;
  try {
    data = execFileSync(process.env.LAB_PYTHON, ["transport.py"], {
      input: JSON.stringify({ ...JSON.parse(options.body), ...generation }),
      maxBuffer: 8 * 1024 * 1024,
    });
  } catch (error) {
    // Forward transport.RATE_LIMIT_EXIT before Pi turns it into a generic error.
    if (error.status === 29) {
      const delay = JSON.parse(String(error.stdout || "null"));
      writeFileSync(1, JSON.stringify(delay));
      process.exit(29);
    }
    throw error;
  }
  return new Response(data, {
    headers: { "content-type": "text/event-stream" },
  });
}
const agent = new Agent({
  initialState: { model, systemPrompt: messages[0].content, messages: history },
  streamFn: (m, c, o) =>
    streamSimple(m, c, {
      ...o,
      apiKey: "local-transport",
      fetch: transport,
      maxTokens: 16384,
      maxRetries: 0,
    }),
});
await agent.prompt(messages.at(-1).content);
const last = agent.state.messages.at(-1);
if (last.role !== "assistant") {
  console.error(
    "Pi request failed:",
    last.stopReason,
    (last.errorMessage || "").replace(/sk-\S+/g, "[redacted]").slice(0, 160),
  );
  process.exit(1);
}
console.log(
  JSON.stringify({
    text: last.content
      .filter((c) => c.type === "text")
      .map((c) => c.text)
      .join(""),
    usage: last.usage ?? {},
    stopReason: last.stopReason,
  }),
);
