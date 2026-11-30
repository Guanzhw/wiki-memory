// Object fields shared by the two JavaScript host adapters.
export const extraFields = {
  create: ["title", "text", "kind", "description", "attachment_path"],
  edit: ["ref", "before", "after", "field"],
  search: ["kind", "media_type"],
  read: ["part"],
};
export const requiredFields = { create: [], edit: ["ref", "before", "after"], search: [] };
export function properties(op) {
  return Object.fromEntries((extraFields[op] ?? []).map(name => [name, { type: "string" }]));
}
export function displayObject(result, images) {
  if (!result || result.representation !== "original" || typeof result.data !== "string") return null;
  const { data, ...meta } = result;
  if (images && meta.media_type.startsWith("image/")) {
    return [{ type: "text", text: JSON.stringify(meta) }, { type: "image", mimeType: meta.media_type, data }];
  }
  return [{ type: "text", text: JSON.stringify({ ...meta, representation: "description" }) }];
}

export async function liveIndex(view, ctx, send) {
  if (ctx.pending?.length) {
    await send({ op: "ack", changes: ctx.pending });
    ctx.pending = [];
  }
  const current = await send({ op: "context" });
  const editable = value => `\nEditable INDEX: ${value.ref}\n${value.text}\n`;
  const prior = editable(view.editable_index);
  const body = view.index.endsWith(prior) ? view.index.slice(0, -prior.length) : view.index;
  ctx.pending = current.changes;
  const notices = current.changes.map(c => `${c.change}: ${c.title} (${c.ref})`);
  return [body + editable(current), ...notices].join("\n");
}
