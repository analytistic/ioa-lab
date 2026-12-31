import test from "node:test";
import assert from "node:assert/strict";
import {
  Graph,
  graphBinding,
  relations,
} from "../dashboard/knowledge-model.js";

test("an old experiment or a demo never inherits the preview", () => {
  const graph = { digest: "f".repeat(64), day: 5 };
  assert.equal(graphBinding("EXP-009", undefined), null);
  assert.equal(graphBinding(null, graph), null);
  assert.equal(graphBinding("EXP-009", { ...graph, digest: "preview" }), null);
  assert.equal(graphBinding("EXP-009", { ...graph, day: 0 }), null);
  assert.deepEqual(graphBinding("new", graph), { ...graph, experiment: "new" });
});

test("time travel respects publication, effect, withdrawal and references", () => {
  const g = new Graph({
    schema: 1,
    end: 10,
    nodes: [
      ["source", "pkg", "说明", "含义", ""],
      ["rule", "pkg", "签收", "适用条件", ""],
    ],
    versions: [
      [0, 2, 2, "documentation", "材料", "来源", []],
      [1, 3, 4, "local", "甲组", "模拟", [[0, "依据"]]],
      [
        1,
        6,
        8,
        "amend",
        "双方",
        "模拟",
        [
          [0, "依据"],
          [1, "更新"],
        ],
      ],
      [
        1,
        9,
        9,
        "withdraw",
        "结束",
        "模拟",
        [
          [0, "依据"],
          [2, "更新"],
        ],
      ],
    ],
  });
  const [source, n] = g.nodes;
  g.at(1);
  assert.equal(g.visible.length, 0);
  g.at(2);
  assert.equal(g.search("签收").length, 0);
  assert.equal(source.outgoing.length, 0);
  g.at(3);
  assert.equal(n.current, null);
  assert.equal(n.pending.value, "甲组");
  g.at(6);
  assert.equal(n.current.value, "甲组");
  assert.equal(n.pending.value, "双方");
  assert.equal(source.outgoing.length, 1);
  g.at(8);
  assert.equal(n.current.value, "双方");
  assert.equal(n.pending, null);
  g.at(9);
  assert.equal(n.current.kind, "withdraw");
  g.at(2);
  assert.equal(n.current, null);
  assert.equal(source.outgoing.length, 0);
  assert.deepEqual(g.search("签收"), []);
});

test("published tasks support exact lookup, without exposing future notices", () => {
  const g = new Graph({
    schema: 1,
    end: 9,
    nodes: [
      ["cash-01-09-17", "retail", "核查金额与集中度", "说明", ""],
      ["cash-01-09", "retail", "核查金额", "说明", ""],
    ],
    versions: [
      [0, 7, 7, "method", { bulletin: "Concentration" }, "desk", []],
      [1, 9, 9, "criterion", { bulletin: "Sales share" }, "desk", []],
    ],
  });
  g.at(7);
  assert.equal(g.search("Sales share").length, 0);
  g.at(9);
  assert.deepEqual(
    g.search("cash-01-09").map((n) => n.key),
    ["cash-01-09"],
  );
  assert.equal(g.search("Sales share").length, 1);
  assert.equal(g.search("核查金额").length, 2);
});

test("the dated edition hides later insertions and highlights the actual line after filtering", () => {
  const make = (key, day, bulletin) => [
    key,
    day,
    day,
    "composed",
    { host: "source.txt", bulletin, facts: [] },
    "",
    [],
  ];
  const graph = new Graph(
    {
      schema: 1,
      end: 7,
      nodes: [
        ["a", "pkg", "甲", "甲", ""],
        ["b", "pay", "乙", "乙", ""],
      ],
      versions: [make(0, 4, "first"), make(1, 6, "later")],
    },
    {
      "source.txt": {
        title: "Institutional copy",
        lines: ["intro", "", "later", "", "first", "tail"],
        starts: [1, 6, 6, 4, 4, 1],
        entries: { a: 4, b: 2 },
      },
    },
  );
  const [a, b] = graph.nodes;
  graph.at(7);
  assert.equal(graph.edition(a).target, 4);
  graph.at(4);
  const current = graph.edition(a);
  assert.equal(current.target, 2);
  assert.equal(current.anchor, 0);
  assert.equal(
    current.lines.map((l) => l.text).join("\n"),
    "intro\n\nfirst\ntail",
  );
  assert.equal(graph.edition(b), null);
  graph.at(3);
  assert.equal(graph.edition(a), null);
});

test("a cross-domain dependency has a direction and a shared source works both ways", () => {
  const f = { doc: "one", seq: 1, text: "same passage" };
  const make = (i, day, facts, edges) => [
    i,
    day,
    day,
    "composed",
    { facts },
    "",
    edges,
  ];
  const g = new Graph({
    schema: 1,
    end: 12,
    nodes: [
      ["a", "pay", "甲", "第一项", ""],
      ["b", "pay", "乙", "第二项", ""],
      ["c", "cross", "丙", "第三项", ""],
    ],
    versions: [
      make(0, 1, [f], []),
      make(1, 2, [f], [[0, "共用依据"]]),
      make(2, 4, [], [[0, "跨域合成"]]),
    ],
  });
  const [a, b, c] = g.nodes;
  g.at(4);
  assert.equal(relations(c).uses[0].node, a);
  assert.equal(relations(a).usedBy[0].node, c);
  assert.equal(relations(a).shared[0].node, b);
  assert.equal(relations(b).shared[0].reason, f.text);
  g.at(3);
  assert.equal(relations(a).usedBy.length, 0);
  assert.equal(relations(a).shared.length, 1);
});
