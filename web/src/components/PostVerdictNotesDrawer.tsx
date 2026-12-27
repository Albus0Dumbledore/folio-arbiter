import React, { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Lock, MessageSquare, Send, X } from "lucide-react";
import { api } from "@/api/client";
import type { ArbitrationRunView, PostVerdictNote } from "@/api/types";
import { fmtDateTime } from "@/lib/format";

export function PostVerdictNotesDrawer({
  run,
  onClose,
}: {
  run: ArbitrationRunView | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [authorAlias, setAuthorAlias] = useState("operator");
  const [humanRationale, setHumanRationale] = useState("");
  const [localNotes, setLocalNotes] = useState<PostVerdictNote[]>([]);

  const mutation = useMutation({
    mutationFn: (payload: {
      runId: string;
      author_alias: string;
      human_rationale: string;
    }) =>
      api.addPostVerdictNote(payload.runId, {
        author_alias: payload.author_alias,
        human_rationale: payload.human_rationale,
      }),
    onSuccess: (res, variables) => {
      const raw: PostVerdictNote =
        "note" in res ? res.note : (res as PostVerdictNote);
      const created: PostVerdictNote = {
        ...raw,
        run_id: raw.run_id || variables.runId,
      };
      setLocalNotes((prev) => [created, ...prev]);
      setHumanRationale("");
      queryClient.invalidateQueries({
        queryKey: ["arbitration", variables.runId],
      });
      queryClient.invalidateQueries({ queryKey: ["arbitrations"] });
    },
  });

  useEffect(() => {
    setHumanRationale("");
    mutation.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.run_id]);

  if (!run) return null;

  const existingNotes = run.post_verdict_notes ?? [];
  const mergedNotes = [
    ...localNotes.filter(
      (ln) =>
        ln.run_id === run.run_id &&
        !existingNotes.some((en) => en.id && ln.id && en.id === ln.id)
    ),
    ...existingNotes,
  ];

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = humanRationale.trim();
    if (!trimmed) return;
    mutation.mutate({
      runId: run.run_id,
      author_alias: authorAlias.trim() || "operator",
      human_rationale: trimmed,
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-xs">
      <div className="flex h-full w-full max-w-md flex-col border-l border-[#1E293B] bg-[#0B1120] shadow-2xl">
        {/* Drawer Header */}
        <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#111827] px-5 py-4">
          <div className="flex items-center gap-2">
            <MessageSquare className="h-4 w-4 text-indigo-400" />
            <div>
              <h3 className="text-sm font-bold text-white">
                Post-Verdict Audit Notes
              </h3>
              <p className="font-mono text-[11px] text-slate-400">
                {run.ticker ?? "—"} · {run.arb_tag ?? run.run_id}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            aria-label="Close drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Isolation Guardrail Banner */}
        <div className="flex items-start gap-2.5 border-b border-indigo-500/30 bg-indigo-950/30 px-5 py-3 text-xs text-indigo-200">
          <Lock className="mt-0.5 h-4 w-4 shrink-0 text-indigo-400" />
          <div>
            <span className="font-semibold">
              Isolated Post-Verdict Ledger Only:
            </span>{" "}
            Notes saved here are stored exclusively in{" "}
            <code className="font-mono">post_verdict_notes</code> and are{" "}
            <strong>never</strong> serialized into LLM prompts or{" "}
            <code className="font-mono">EvidenceBundle</code>.
          </div>
        </div>

        {/* Existing Notes List */}
        <div className="flex-1 space-y-3 overflow-y-auto p-5">
          {mergedNotes.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
              No post-verdict notes recorded for this run yet.
            </div>
          ) : (
            mergedNotes.map((note, idx) => (
              <div
                key={note.id ?? idx}
                className="arb-panel space-y-1.5 p-3.5 text-xs"
              >
                <div className="flex items-center justify-between text-[11px] text-slate-400">
                  <span className="font-mono font-semibold text-slate-200">
                    {note.author_alias}
                  </span>
                  <span>{fmtDateTime(note.created_at_utc)}</span>
                </div>
                <p className="whitespace-pre-wrap leading-relaxed text-slate-200">
                  {note.human_rationale}
                </p>
              </div>
            ))
          )}
        </div>

        {/* Append Note Form */}
        <form
          onSubmit={handleSubmit}
          className="space-y-3 border-t border-[#1E293B] bg-[#111827] p-5"
        >
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Author Alias
            </label>
            <input
              type="text"
              value={authorAlias}
              onChange={(e) => setAuthorAlias(e.target.value)}
              placeholder="operator"
              maxLength={60}
              className="arb-input font-mono text-xs"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Post-Verdict Human Rationale
            </label>
            <textarea
              rows={3}
              value={humanRationale}
              onChange={(e) => setHumanRationale(e.target.value)}
              placeholder="Record post-decision execution context, limit price rationale, or retrospective observations..."
              className="arb-input resize-none text-xs"
              required
            />
          </div>

          {mutation.isError && (
            <div className="rounded border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
              {mutation.error instanceof Error
                ? mutation.error.message
                : "Failed to save note"}
            </div>
          )}

          <button
            type="submit"
            disabled={mutation.isPending || !humanRationale.trim()}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            {mutation.isPending ? "Saving Note..." : "Append Post-Verdict Note"}
          </button>
        </form>
      </div>
    </div>
  );
}
