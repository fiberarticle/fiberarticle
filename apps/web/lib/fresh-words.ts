import { Extension } from "@tiptap/react";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";

const key = new PluginKey<DecorationSet>("freshWords");

/** All words of a passage are there after this long, however many they are. */
const MOST = 2600;

/** Lets the words an edit brought in appear one after the other. It only
 * dresses them up: the text itself is in the document from the start. */
export const FreshWords = Extension.create({
  name: "freshWords",
  addProseMirrorPlugins() {
    return [
      new Plugin<DecorationSet>({
        key,
        state: {
          init: () => DecorationSet.empty,
          apply(tr, now) {
            const range = tr.getMeta(key) as { from: number; to: number } | "over" | undefined;
            if (range === "over") return DecorationSet.empty;
            if (!range) return now.map(tr.mapping, tr.doc);
            const words: [number, number][] = [];
            tr.doc.nodesBetween(range.from, range.to, (node, pos) => {
              if (!node.isText) return;
              for (const word of node.text!.matchAll(/\S+/g)) {
                const from = pos + word.index;
                const to = from + word[0].length;
                if (to > range.from && from < range.to) words.push([Math.max(from, range.from), Math.min(to, range.to)]);
              }
            });
            const step = Math.min(26, MOST / Math.max(1, words.length));
            return DecorationSet.create(
              tr.doc,
              words.map(([from, to], i) =>
                Decoration.inline(from, to, { class: "fa-fresh", style: `animation-delay:${Math.round(i * step)}ms` })
              )
            );
          },
        },
        props: { decorations: (state) => key.getState(state) },
        view: (view) => {
          let timer: ReturnType<typeof setTimeout> | undefined;
          return {
            update(_, before) {
              const now = key.getState(view.state);
              if (now === DecorationSet.empty || key.getState(before) !== DecorationSet.empty) return;
              clearTimeout(timer);
              timer = setTimeout(() => {
                if (!view.isDestroyed) view.dispatch(view.state.tr.setMeta(key, "over").setMeta("addToHistory", false));
              }, MOST + 600);
            },
            destroy: () => clearTimeout(timer),
          };
        },
      }),
    ];
  },
});

export const freshWords = key;
