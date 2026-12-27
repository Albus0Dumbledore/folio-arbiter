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
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/45 backdrop-blur-xs dark:bg-black/65">
      <div className="flex h-full w-full max-w-md flex-col border-l border-[#E2E8F0] bg-[#F8FAFC] shadow-2xl dark:border-[#1E293B] dark:bg-[#0B1120]">
        {/* Drawer Header */}
        <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4 dark:border-[#1E293B] dark:bg-[#111827]">
          <div className="flex items-center gap-2">
            <MessageSquare className="h-4 w-4 text-[#059669]" />
            <div>
              <h3 className="text-sm font-bold text-[#0F172A] dark:text-white">
                事后复盘备注（物理隔离）
              </h3>
              <p className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                {run.ticker ?? "—"} · {run.arb_tag ?? run.run_id}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-white"
            aria-label="关闭抽屉"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Isolation Guardrail Banner */}
        <div className="flex items-start gap-2.5 border-b border-emerald-200 bg-[#E6F4EA] px-5 py-3 text-xs text-emerald-900 dark:border-emerald-500/30 dark:bg-emerald-950/30 dark:text-emerald-200">
          <Lock className="mt-0.5 h-4 w-4 shrink-0 text-[#059669] dark:text-emerald-400" />
          <div>
            <span className="font-semibold">盲评隔离红线保障：</span>
            此处保存的人类复盘记录仅写入独立的{" "}
            <code className="font-mono">post_verdict_notes</code>{" "}
            数据表，<strong>绝不会</strong>序列化进任何 LLM 提示词或冻结证据包中。
          </div>
        </div>

        {/* Existing Notes List */}
        <div className="flex-1 space-y-3 overflow-y-auto p-5">
          {mergedNotes.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-300 bg-white/60 p-6 text-center text-xs text-slate-500 dark:border-slate-700 dark:bg-slate-900/40">
              本条裁决尚未记录事后人类复盘备注。
            </div>
          ) : (
            mergedNotes.map((note, idx) => (
              <div
                key={note.id ?? idx}
                className="fl-card space-y-1.5 p-3.5 text-xs"
              >
                <div className="flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
                  <span className="font-mono font-semibold text-[#0F172A] dark:text-slate-200">
                    {note.author_alias}
                  </span>
                  <span>{fmtDateTime(note.created_at_utc)}</span>
                </div>
                <p className="whitespace-pre-wrap leading-relaxed text-slate-700 dark:text-slate-200">
                  {note.human_rationale}
                </p>
              </div>
            ))
          )}
        </div>

        {/* Append Note Form */}
        <form
          onSubmit={handleSubmit}
          className="space-y-3 border-t border-[#E2E8F0] bg-white p-5 dark:border-[#1E293B] dark:bg-[#111827]"
        >
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
              记录人署名
            </label>
            <input
              type="text"
              value={authorAlias}
              onChange={(e) => setAuthorAlias(e.target.value)}
              placeholder="例如：Alice / Bob"
              maxLength={60}
              className="arb-input font-mono text-xs"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
              事后复盘说明
            </label>
            <textarea
              rows={3}
              value={humanRationale}
              onChange={(e) => setHumanRationale(e.target.value)}
              placeholder="记录裁决后的执行决策、限价设定依据或事后观察..."
              className="arb-input resize-none text-xs"
              required
            />
          </div>

          {mutation.isError && (
            <div className="rounded border border-rose-200 bg-[#FCE8E6] px-3 py-2 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/40 dark:text-rose-200">
              {mutation.error instanceof Error
                ? mutation.error.message
                : "保存备注失败"}
            </div>
          )}

          <button
            type="submit"
            disabled={mutation.isPending || !humanRationale.trim()}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#059669] px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            {mutation.isPending ? "正在保存..." : "追加事后复盘备注"}
          </button>
        </form>
      </div>
    </div>
  );
}
