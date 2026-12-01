import { properties, requiredFields, displayObject, liveIndex, fromMessage } from "../object_tools.mjs";
import { randomUUID } from "node:crypto";
import { requestMemory as request } from "../node_bridge.mjs";

const memoryType = "wiki-memory-index";

function session(ctx) {
  return "pi:" + ctx.sessionManager.getSessionId();
}

function latestPrompt(messages) {
  const entry = messages.findLast(message => message.role === "user");
  if (typeof entry?.content === "string") return entry.content;
  return (entry?.content || []).filter(block => block.type === "text").map(block => block.text).join("\n");
}

export default function wikiMemory(pi) {
  const views = new Map();
  function state(ctx) {
    const key = JSON.stringify([ctx.cwd, session(ctx)]);
    if (!views.has(key)) views.set(key, { prompt: undefined, view: undefined });
    return views.get(key);
  }
  function prepare(ctx, messages = []) {
    const current = state(ctx);
    if (!current.view) {
      const prompt = current.prompt ?? latestPrompt(messages);
      current.view = request(ctx.cwd, { op: "prepare", session: session(ctx), prompt }).catch(error => {
        current.view = undefined;
        throw error;
      });
    }
    return current.view;
  }

  pi.on("before_agent_start", (event, ctx) => {
    const current = state(ctx);
    current.prompt = event.prompt;
    current.view = undefined;
  });
  pi.on("session_compact", (_event, ctx) => { state(ctx).view = undefined; });
  pi.on("session_shutdown", (_event, ctx) => {
    views.delete(JSON.stringify([ctx.cwd, session(ctx)]));
  });
  pi.on("context", async (event, ctx) => {
    state(ctx).attachments = event.messages.findLast(m => m.role === "user")?.content;
    const index = await liveIndex(await prepare(ctx, event.messages), state(ctx),
      op => request(ctx.cwd, { ...op, session: session(ctx) }));
    // Pi applies this hook to a request copy. A view never enters the persistent transcript.
    const messages = event.messages.filter(m => m.role !== "custom" || m.customType !== memoryType);
    const memory = { role: "custom", customType: memoryType, content: index, display: false, timestamp: 0 };
    return { messages: [memory, ...messages] };
  });

  const tools = [
    ["create", "Create a reusable knowledge page or save a reference attachment from attachment_path or attachment_number (1-based in latest user message). Optional title, description and project."],
    ["edit", "Edit one unique passage or a title or description at a stable ref."],
    ["prepare", "Refresh this task's project index after new information arrives.", "prompt", "Task to use when preparing the index."],
    ["ingest", "Archive source material for reuse. Use wiki_create for a new maintainable fact and wiki_edit when that fact changes. Skip recaps and change notes.", "source", "Exact observation to store."],
    ["search", "Find literal text in the project memory for this task.", "query", "Literal search text."],
    ["delete", "Remove an original source from current project memory.", "ref", "Original source reference."],
    ["read", "Read an original or a page by the logical link shown in the project index.", "ref", "Logical link or relative page name."],
    ["list", "List the project memory pages available for this task."],
  ];
  for (const [op, description, field, fieldDescription] of tools) {
    pi.registerTool({
      name: "wiki_" + op,
      label: "Wiki memory · " + op,
      description,
      parameters: {
        type: "object", additionalProperties: false,
        properties: {
          ...properties(op),
          project: { type: "string", description: "Optional target project; defaults to current." },
          ...(["list", "read", "search"].includes(op) ? { session: { type: "string", description: "Optional target project snapshot." } } : {}),
          ...(field ? { [field]: { type: "string", description: fieldDescription } } : {}),
        },
        required: requiredFields[op] ?? (field && op !== "prepare" ? [field] : []),
      },
      async execute(_id, args, signal, _onUpdate, ctx) {
        let result;
        if (op === "prepare" && args.project) {
          result = await request(ctx.cwd, { op, project: args.project, prompt: args.prompt ?? state(ctx).prompt ?? "",
            session: randomUUID() }, signal);
        } else if (op === "prepare") {
          const current = state(ctx);
          current.prompt = args.prompt ?? current.prompt;
          current.view = undefined;
          result = (await prepare(ctx)).index;
        } else {
          const operation = { op, ...(op === "create" ? fromMessage(args, state(ctx).attachments) : args) };
          if (op === "read") operation.delivery = "images";

          if (op !== "ingest" && op !== "delete") {
            await prepare(ctx);
            operation.default_session = session(ctx);
          }
          result = await request(ctx.cwd, operation, signal);
        }
        return { content: displayObject(result, true) ?? [{ type: "text", text: typeof result === "string" ? result : JSON.stringify(result) }], details: {} };
      },
    });
  }
}
