import { randomUUID } from "node:crypto";
import { requestMemory } from "../node_bridge.mjs";

const tools = [
  ["ingest", "Save a completed project observation for future sessions.", "source"],
  ["prepare", "Refresh this session's project index for a task.", "prompt"],
  ["list", "List the logical wiki pages in the current snapshot."],
  ["delete", "Remove an original source from current project memory.", "ref"],
  ["read", "Read a logical wiki page or original source from the current snapshot.", "ref"],
  ["search", "Find literal text in the current snapshot.", "query"],
];

function snapshotFields(name) {
  return ["read", "search", "list"].includes(name) ? { session: { type: "string", description: "Optional target project snapshot." } } : {};
}

function textOf(parts) {
  return (parts || []).filter(part => part.type === "text").map(part => part.text).join("\n");
}

function format(result) {
  return typeof result === "string" ? result : JSON.stringify(result);
}

// Keep one pinned view across the model's tool-driven continuations. A new human
// message or compaction starts a fresh view; other sessions keep their snapshots.
function memory(python) {
  const sessions = new Map();
  function prepare(directory, id, task, signal, promptOverride) {
    const old = sessions.get(id);
    const current = task ?? old?.task ?? { id: "", text: "" };
    if (promptOverride === undefined && old?.directory === directory && old.task.id === current.id && old.task.text === current.text && old.view) return old.view;
    const entry = { directory, task: current };
    sessions.set(id, entry);
    entry.view = requestMemory(directory, { op: "prepare", session: `opencode:${id}`, prompt: promptOverride ?? current.text }, signal, python)
      .catch(error => { delete entry.view; throw error; });
    return entry.view;
  }
  return {
    forget: id => sessions.delete(id),
    refresh: id => { const stored = sessions.get(id); if (stored) delete stored.view; },
    async index(directory, id, task) {
      const { index } = await prepare(directory, id, task);
      return `<wiki-memory-project-index>\n${index}\n</wiki-memory-project-index>`;
    },
    async execute(directory, id, name, field, args, signal) {
      if (name === "prepare" && args.project) {
        return format(await requestMemory(directory, { op: name, project: args.project, prompt: args.prompt,
          session: args.session ?? randomUUID() }, signal, python));
      }
      if (name === "prepare") {
        return format(await prepare(directory, id, undefined, signal, args.prompt));
      }
      const request = { op: name, project: args.project, session: args.session };
      if (field) request[field] = args[field];
      if (name !== "ingest" && name !== "delete") {
        await prepare(directory, id, undefined, signal);
        request.default_session = `opencode:${id}`;
      }
      return format(await requestMemory(directory, request, signal, python));
    },
  };
}

export function createPlugin(python, loadV1Tool) {
  return {
    id: "wiki-memory",
    async setup(host) {
      const wiki = memory(python);
      const directory = async id => (await host.session.get({ sessionID: id })).location.directory;
      await host.session.hook("context", async event => {
        const users = event.messages.filter(message => message.role === "user");
        const user = users.at(-1);
        const task = user && { id: user.id || String(users.length), text: textOf(user.content) };
        const index = await wiki.index(await directory(event.sessionID), event.sessionID, task);
        event.system = event.system.filter(part => !part.text?.startsWith("<wiki-memory-project-index>\n"));
        event.system.push({ type: "text", text: index });
      });
      await host.session.hook("compaction", event => { wiki.refresh(event.sessionID); });
      await host.tool.transform(editor => {
        for (const [name, description, field] of tools) {
          editor.add({
            name: `wiki_${name}`, description,
            input: { type: "object", properties: { project: { type: "string", description: "Optional target project; defaults to current." }, ...snapshotFields(name), ...(field ? { [field]: { type: "string" } } : {}) }, required: field ? [field] : [], additionalProperties: false },
            async execute(input, ctx) {
              return { content: await wiki.execute(await directory(ctx.sessionID), ctx.sessionID, name, field, input, ctx.signal) };
            },
          });
        }
      });
      const events = new AbortController();
      void (async () => {
        try {
          for await (const event of host.event.subscribe({ types: ["session.deleted"], signal: events.signal })) {
            wiki.forget(event.data.sessionID);
          }
        } catch (error) {
          if (!events.signal.aborted) console.warn("wiki-memory session cleanup stream ended", error.name);
        }
      })();
      return () => events.abort();
    },
    async server(host) {
      const tool = await loadV1Tool();
      const wiki = memory(python);
      // V1's message transform contains the exact outgoing conversation, including
      // the latest user prompt after resuming a session. Add context to its draft.
      const definitions = Object.fromEntries(tools.map(([name, description, field]) => [
        `wiki_${name}`, tool({
          description, args: { project: tool.schema.string().optional(), ...Object.fromEntries(
            Object.keys(snapshotFields(name)).map(k => [k, tool.schema.string().optional()])),
            ...(field ? { [field]: tool.schema.string() } : {}) },
          execute: (input, ctx) => wiki.execute(ctx.directory, ctx.sessionID, name, field, input, ctx.abort),
        }),
      ]));
      return {
        tool: definitions,
        event: async ({ event }) => {
          if (event.type === "session.deleted") wiki.forget(event.properties.info.id);
        },
        "experimental.session.compacting": async ({ sessionID }) => { wiki.refresh(sessionID); },
        "experimental.chat.messages.transform": async (_input, output) => {
          const user = output.messages.findLast(message => message.info.role === "user");
          if (!user) return;
          const { sessionID, id } = user.info;
          const memoryID = `${id}-wiki-memory`;
          const parts = user.parts.filter(part => part.id !== memoryID);
          const index = await wiki.index(host.directory, sessionID, { id, text: textOf(parts) });
          // Replace the outbound array rather than mutate any persisted user part.
          user.parts = [{ type: "text", text: index, synthetic: true, id: memoryID, messageID: id, sessionID }, ...parts];
        },
      };
    },
  };
}
