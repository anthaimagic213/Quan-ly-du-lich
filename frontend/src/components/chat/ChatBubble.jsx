import { CheckCircle2, Clock, Image as ImageIcon, RotateCcw, ShieldAlert, XCircle } from 'lucide-react'
import { CHAT_SOURCE_LABELS } from '../../utils/constants'
import MarkdownText from '../common/MarkdownText'
import ChatMascot from './ChatMascot'

/** Một tin nhắn. Tin của trợ lý hiện markdown (không bao giờ chèn HTML thô) + nguồn trích dẫn + thẻ xác nhận HITL. */
export default function ChatBubble({ message, onRetry, onConfirmAction, onCancelAction, actionBusy }) {
  if (message.role === 'user') {
    return (
      <div className="flex flex-col items-end gap-1">
        {(message.has_image || message.imagePreview) && (
          <span className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2.5 py-0.5 text-[11px] font-medium text-brand-700 ring-1 ring-brand-200">
            <ImageIcon className="size-3" aria-hidden="true" />
            Đã đính kèm ảnh
          </span>
        )}
        <p className="max-w-[85%] rounded-2xl rounded-br-md bg-brand-600 px-3.5 py-2 text-sm leading-relaxed break-words whitespace-pre-wrap text-white">
          {message.content}
        </p>
      </div>
    )
  }

  const streaming = message.status === 'streaming'
  const toolAction = message.tool_action

  return (
    <div className="flex items-start gap-2">
      <ChatMascot size={30} mood={streaming ? 'thinking' : 'happy'} className="mt-0.5 shrink-0" />
      <div className="min-w-0 flex-1">
        <div
          className="inline-block max-w-full rounded-2xl rounded-tl-md bg-slate-100 px-3.5 py-2.5 break-words"
        >
          {message.content ? (
            <MarkdownText content={message.content} />
          ) : streaming ? (
            <TypingDots />
          ) : (
            <p className="text-sm text-slate-500 italic">Không có nội dung.</p>
          )}
        </div>

        {toolAction && (
          <ToolActionCard
            action={toolAction}
            busy={actionBusy}
            onConfirm={onConfirmAction ? () => onConfirmAction(toolAction.action_id) : undefined}
            onCancel={onCancelAction ? () => onCancelAction(toolAction.action_id) : undefined}
          />
        )}

        {message.status === 'error' && (
          <p className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-rose-600">
            {message.error}
            {onRetry && (
              <button type="button" onClick={onRetry} className="inline-flex items-center gap-1 font-medium underline">
                <RotateCcw className="size-3" aria-hidden="true" />
                Thử lại
              </button>
            )}
          </p>
        )}
        {message.status === 'stopped' && <p className="mt-1 text-xs text-slate-500">Đã dừng trả lời.</p>}

        {message.sources?.length > 0 && (
          <div className="mt-1.5 flex flex-wrap items-center gap-1">
            <span className="text-[11px] text-slate-500">Nguồn:</span>
            {message.sources.map((source) => (
              <span
                key={`${source.index}-${source.title}`}
                title={CHAT_SOURCE_LABELS[source.source_type] ?? source.source_type}
                className="max-w-full truncate rounded-full bg-white px-2 py-0.5 text-[11px] text-slate-600 ring-1 ring-slate-200"
              >
                {source.title}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

function ToolActionCard({ action, busy, onConfirm, onCancel }) {
  const isPending = action.status === 'pending'
  const isConfirmed = action.status === 'confirmed'
  const isCancelled = action.status === 'cancelled' || action.status === 'expired'

  return (
    <div className="mt-2 rounded-xl border border-brand-200 bg-white p-3 text-xs shadow-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-slate-900">{action.title}</span>
        {isPending && (
          <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-amber-200">
            <Clock className="size-3" aria-hidden="true" />
            Chờ xác nhận
          </span>
        )}
        {isConfirmed && (
          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-200">
            <CheckCircle2 className="size-3" aria-hidden="true" />
            Đã thực hiện
          </span>
        )}
        {isCancelled && (
          <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
            <XCircle className="size-3" aria-hidden="true" />
            {action.status === 'expired' ? 'Đã hết hạn' : 'Đã huỷ'}
          </span>
        )}
        {action.status === 'failed' && (
          <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700 ring-1 ring-rose-200">
            <ShieldAlert className="size-3" aria-hidden="true" />
            Thất bại
          </span>
        )}
      </div>
      <p className="mt-1 text-slate-600">{action.summary}</p>
      {action.result_message && (
        <div className="mt-2 rounded-lg bg-slate-50 px-2.5 py-1.5 text-slate-700">
          <MarkdownText content={action.result_message} />
        </div>
      )}
      {isPending && action.action_id && (
        <div className="mt-2.5 flex items-center gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onConfirm}
            className="rounded-lg bg-brand-600 px-3 py-1.5 font-medium text-white transition hover:bg-brand-700 disabled:opacity-60"
          >
            {busy ? 'Đang xử lý…' : 'Xác nhận thực hiện'}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={onCancel}
            className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-60"
          >
            Huỷ bỏ
          </button>
        </div>
      )}
    </div>
  )
}

function TypingDots() {
  return (
    <span className="flex h-5 items-center gap-1" role="status" aria-label="Đang trả lời">
      {[0, 150, 300].map((delay) => (
        <span
          key={delay}
          className="size-1.5 animate-bounce rounded-full bg-slate-400"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))}
    </span>
  )
}
