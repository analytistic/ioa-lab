// This is the operator's task graph. Nothing here enters an agent prompt.
export const clusters = {
  cross: ["跨域", 500, 330, 150, 3],
  retail: ["零售与商品", 220, 210, 207, 0],
  pay: ["支付渠道", 125, 504, 111, 0],
  nli: ["标注复核", 550, 148, 145, 1],
  emotion: ["情绪标注", 362, 509, 121, 1],
  pkg: ["科研软件", 534, 358, 120, 1],
  curve: ["国债期限", 842, 110, 96, 2],
  rate: ["隔夜市场", 884, 342, 100, 2],
  fx: ["外汇报价", 786, 550, 88, 2],
  venture: ["创业投资", 805, 322, 206, 2],
  bulletin: ["政策公告", 654, 490, 77, 2],
};

export const types = {
  concept: "候选知识",
  composed: "合成知识",
  evidence: "原文要点",
  method: "复核方法",
  criterion: "项目概念",
  measure: "基础指标",
  record: "首次记录",
  reading: "指标",
  material: "资料批次",
  policy: "政策",
  documentation: "发布说明",
  revision: "补充记录",
  local: "模拟项目通知",
  amend: "模拟修订",
  withdraw: "模拟撤回",
};

export function graphBinding(experiment, graph) {
  if (
    !experiment ||
    !graph ||
    !Number.isInteger(graph.day) ||
    graph.day < 1 ||
    !/^[a-f0-9]{64}$/.test(graph.digest)
  )
    return null;
  return { experiment, digest: graph.digest, day: graph.day };
}

export async function loadGraph(digest, signal, composed = false) {
  if (digest !== "preview" && !/^[a-f0-9]{64}$/.test(digest))
    throw Error("无效图谱编号");
  // A research release also covers the documents and task dependencies.
  // Its ID differs from the digest of the compressed visualization alone.
  if (composed) {
    const pin = await fetch("graphs/" + digest + ".sha256", { cache: "no-store", signal });
    if (!pin.ok) throw Error("未找到本次实验对应的图谱索引");
    digest = (await pin.text()).trim();
    if (!/^[a-f0-9]{64}$/.test(digest)) throw Error("图谱索引无效");
  }
  const response = await fetch("graphs/" + digest + ".json.gz", {
    cache: "no-store",
    signal,
  });
  if (!response.ok) throw Error("未找到相应的资料快照");
  const bytes = await response.arrayBuffer();
  if (digest !== "preview") {
    const hash = await crypto.subtle.digest("SHA-256", bytes);
    const id = Array.from(new Uint8Array(hash), (v) =>
      v.toString(16).padStart(2, "0"),
    ).join("");
    if (id !== digest) throw Error("资料快照和实验记录不一致");
  }
  let stream = new Blob([bytes]).stream();
  if (new Uint8Array(bytes)[0] === 31)
    stream = stream.pipeThrough(new DecompressionStream("gzip"));
  const data = await new Response(stream).json();
  return new Graph(data.composed ?? data, data.editions);
}

// These are exactly the visible edges drawn by the sky. Shared evidence
// is symmetric, while a cross-domain procedure depends on earlier entries.
export function relations(node) {
  const uses = [],
    usedBy = [],
    shared = [];
  for (const edge of [...node.incoming, ...node.outgoing]) {
    const input = edge.child.node === node;
    const other = input ? edge.parent : edge.child;
    if (edge.relation === "跨域合成") {
      (input ? uses : usedBy).push({
        node: other.node,
        reason: other.node.meaning,
      });
    } else if (edge.relation === "共用依据") {
      const common = node.current.value.facts.filter((f) =>
        other.value.facts.some(
          (a) => a.doc === f.doc && a.seq === f.seq && a.text === f.text,
        ),
      );
      shared.push({
        node: other.node,
        reason: common.map((f) => f.text).join("。"),
      });
    }
  }
  return { uses, usedBy, shared };
}

export class Graph {
  constructor(data, editions = {}) {
    this.editions = editions;
    this.isComposed = data.versions[0]?.[3] === "composed";
    if (data.schema !== 1 || !Number.isInteger(data.end))
      throw Error("不支持的图谱格式");
    this.end = data.end;
    this.nodes = data.nodes.map(
      ([key, group, concept, meaning, scope, xy], i) => ({
        i,
        key,
        xy,
        group,
        concept,
        meaning,
        scope,
        history: [],
        incoming: [],
        outgoing: [],
        title: concept + (scope ? " · " + scope : ""),
        search: [key, concept, scope, clusters[group][0]]
          .join(" ")
          .toLowerCase(),
      }),
    );
    this.versions = data.versions.map(
      ([index, day, from, kind, value, source, links], id) => {
        const node = this.nodes[index];
        const version = { id, node, day, from, kind, value, source, links };
        node.history.push(version);
        return version;
      },
    );
    for (const node of this.nodes) {
      node.first = node.history[0].day;
      node.kind = node.history[0].kind;
      node.search += " " + types[node.kind];
      const entry = node.history[0].value;
      if (node.kind === "composed") {
        node.typeName = entry.label;
        node.search +=
          " " +
          [
            entry.domain,
            entry.label,
            node.meaning,
            entry.host,
            ...entry.facts.flatMap((f) => [f.text, f.title]),
          ]
            .join(" ")
            .toLowerCase();
      }
      if (node.kind === "evidence")
        node.search += " " + [entry.title, entry.doc].join(" ").toLowerCase();
      if (entry?.bulletin) node.search += " " + entry.bulletin.toLowerCase();
    }
    this.at(0);
  }

  at(day) {
    if (this.day === day) return;
    this.day = day;
    this.visible = [];
    this.lines = [];
    this.groups = new Map();
    this.added = 0;
    for (const node of this.nodes) {
      node.current = node.pending = null;
      node.incoming.length = node.outgoing.length = 0;
      if (node.first > day) continue;
      for (const v of node.history) {
        if (v.day > day) break;
        if (v.from > day) node.pending = v;
        else if (!node.current || v.from >= node.current.from) node.current = v;
      }
      this.visible.push(node);
      this.groups.set(node.group, (this.groups.get(node.group) || 0) + 1);
      if (node.first === day) this.added++;
    }
    // Only the chosen time's active and announced versions generate visible edges.
    // Earlier versions remain inspectable as history, not additional concepts.
    for (const node of this.visible) {
      const add = (v) => {
        if (!v) return;
        for (const [id, relation] of v.links) {
          const parent = this.versions[id];
          if (parent.day > day || parent.node === node) continue;
          if (
            v === node.pending &&
            node.incoming.some(
              (link) => link.parent === parent && link.relation === relation,
            )
          )
            continue;
          const edge = { parent, child: v, relation };
          node.incoming.push(edge);
          parent.node.outgoing.push(edge);
          this.lines.push(edge);
        }
      };
      add(node.current);
      add(node.pending);
    }
  }

  // Filter before computing line numbers. The reader and the institutional
  // tool must show the identical text on each day, including blank lines.
  edition(node) {
    if (!node?.current || node.current.kind !== "composed") return null;
    const { host, bulletin } = node.current.value;
    const doc = this.editions[host];
    if (!doc) return null;
    const index = doc.entries[node.key];
    if (doc.lines[index] !== bulletin || doc.starts[index] !== node.current.day)
      return null;
    const added = new Set(Object.values(doc.entries));
    const lines = [];
    let target = -1,
      anchor = -1;
    for (let i = 0; i < doc.lines.length; i++) {
      if (doc.starts[i] > this.day) continue;
      if (i === index) target = lines.length;
      if (i < index && doc.lines[i].trim() && !added.has(i))
        anchor = lines.length;
      lines.push({ text: doc.lines[i], addition: added.has(i) });
    }
    return target < 0
      ? null
      : { title: doc.title, host, day: this.day, lines, target, anchor };
  }

  search(text, limit = 10) {
    const terms = text.trim().toLowerCase().split(/\s+/);
    if (!terms[0]) return [];
    const q = text.trim().toLowerCase();
    const exact = this.visible.find(
      (n) =>
        n.key.toLowerCase() === q ||
        (n.kind === "composed" &&
          (n.concept.toLowerCase() === q ||
            n.current.value.english_name?.toLowerCase() === q)),
    );
    if (exact) return [exact];
    const results = [];
    for (const n of this.visible) {
      if (terms.every((t) => n.search.includes(t))) {
        results.push(n);
        if (results.length === limit) break;
      }
    }
    return results;
  }
}
