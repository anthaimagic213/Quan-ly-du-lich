import { useState } from 'react'
import { MessageSquare, Search, Trash2, X } from 'lucide-react'
import { useChatMessageSearch, useChatSessions, useDeleteChatSession } from '../../hooks/useChat'
import { useToast } from '../../context/ToastContext'
import { formatRelative } from '../../utils/format'
import Spinner from '../common/Spinner'

/** Các cuộc trò chuyện cũ của chính người dùng: mở lại hoặc xoá. */
export default function ChatHistory({ currentId, onOpen, onDeleted }) {
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(20)
  const toast = useToast()
  const { data: sessions, isLoading, error } = useChatSessions()
  const trimmedQuery = query.trim()
  const isSearching = trimmedQuery.length >= 2
  const { data: searchHits = [], isLoading: isSearchLoading } = useChatMessageSearch(query, { limit, offset: 0 })
  const { mutateAsync: remove, isPending } = useDeleteChatSession()
  const totalMatches = searchHits[0]?.total_matches ?? searchHits.length

  async function handleDelete(session) {
    if (!window.confirm(`Xoá cuộc trò chuyện "${session.title || 'Không tên'}"?`)) return
    try {
      await remove(session.id)
      onDeleted?.(session.id)
    } catch (deleteError) {
      toast.error(deleteError.message)
    }
  }

  if (isLoading) return <Spinner label="Đang tải lịch sử…" />
  if (error) return <p className="p-4 text-sm text-rose-600">{error.message}</p>
  if (!sessions?.length) {
    return <p className="p-6 text-center text-sm text-slate-500">Chưa có cuộc trò chuyện nào.</p>
  }

  return (
    <div>
      <div className="border-b border-slate-100 px-3 py-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-slate-400" aria-hidden="true" />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Tìm trong hội thoại của bạn…"
            aria-label="Tìm trong hội thoại của bạn"
            className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-7 text-xs text-slate-900 placeholder:text-slate-400 focus:border-brand-300 focus:bg-white focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              aria-label="Xoá từ khoá tìm kiếm"
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-600"
            >
              <X className="size-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>

      {isSearching ? (
        isSearchLoading ? (
          <Spinner label="Đang tìm trong lịch sử…" />
        ) : searchHits.length === 0 ? (
          <p className="p-6 text-center text-xs text-slate-500">
            Không tìm thấy tin nhắn phù hợp trong kỳ đang chọn.
          </p>
        ) : (
          <div>
            <p className="border-b border-slate-100 px-3 py-1.5 text-[11px] text-slate-500">
              Tìm thấy <strong>{totalMatches}</strong> kết quả trong kỳ đang chọn
            </p>
            <ul className="divide-y divide-slate-100" aria-label="Kết quả tìm kiếm hội thoại">
              {searchHits.map((hit) => (
                <li key={hit.message_id} className="px-3 py-2">
                  <button
                    type="button"
                    onClick={() => onOpen(hit.session_id)}
                    className="flex w-full flex-col gap-1 rounded-lg px-2 py-1.5 text-left hover:bg-slate-50"
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="truncate text-xs font-semibold text-slate-900">
                        {hit.session_title || `Hội thoại #${hit.session_id}`}
                      </span>
                      <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                        {hit.role === 'user' ? 'Bạn hỏi' : 'Tibi đáp'}
                      </span>
                    </span>
                    <span className="line-clamp-2 text-xs text-slate-600">{hit.snippet}</span>
                    <span className="text-[11px] text-slate-400">{formatRelative(hit.created_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
            {totalMatches > searchHits.length && limit < 50 && (
              <div className="p-2 text-center">
                <button
                  type="button"
                  onClick={() => setLimit((prev) => Math.min(50, prev + 20))}
                  className="rounded-lg border border-slate-200 px-3 py-1 text-xs font-medium text-brand-700 hover:bg-slate-50"
                >
                  Xem thêm kết quả ({searchHits.length}/{totalMatches})
                </button>
              </div>
            )}
          </div>
        )
      ) : (
        <ul className="divide-y divide-slate-100">
          {sessions.map((session) => (
            <li key={session.id} className={`flex items-center gap-2 px-3 py-2 ${session.id === currentId ? 'bg-brand-50' : ''}`}>
              <button
                type="button"
                onClick={() => onOpen(session.id)}
                className="flex min-w-0 flex-1 items-start gap-2.5 rounded-lg px-1 py-1 text-left hover:bg-slate-50"
              >
                <MessageSquare className="mt-0.5 size-4 shrink-0 text-slate-400" aria-hidden="true" />
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium text-slate-900">{session.title || 'Không tên'}</span>
                  <span className="block text-xs text-slate-500">
                    {session.message_count} tin · {formatRelative(session.updated_at ?? session.created_at)}
                  </span>
                </span>
              </button>
              <button
                type="button"
                onClick={() => handleDelete(session)}
                disabled={isPending}
                className="rounded-lg p-2 text-slate-400 transition hover:bg-rose-50 hover:text-rose-600"
                aria-label={`Xoá cuộc trò chuyện ${session.title || ''}`}
              >
                <Trash2 className="size-4" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
