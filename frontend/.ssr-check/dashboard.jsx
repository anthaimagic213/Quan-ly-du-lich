import { renderToString } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { ToastProvider } from '../src/context/ToastContext'
import { QUERY_KEYS } from '../src/utils/constants'
import DashboardPage from '../src/pages/admin/DashboardPage'
import AllocationHubPage from '../src/pages/admin/AllocationHubPage'
import AppLayout from '../src/components/layout/AppLayout'
import RegistrationsPage from '../src/pages/admin/RegistrationsPage'
import StatusControl from '../src/pages/admin/dashboard/StatusControl'
import ActionCenter, { buildTasks } from '../src/pages/admin/dashboard/ActionCenter'
import SystemCard from '../src/pages/admin/dashboard/SystemCard'
import ReminderDialog from '../src/components/admin/ReminderDialog'
import EmailLogsPage from '../src/pages/admin/EmailLogsPage'
import EmailDetailModal from '../src/pages/admin/emails/EmailDetailModal'
import { OPTIONS } from './fixtures.js'

const CHECKLIST = [
  { key: 'registration_closed', label: 'Đóng đăng ký', done: true, required: true, detail: null, link: null },
  { key: 'flight_documents', label: 'Đủ giấy tờ để xuất vé', done: false, required: true, detail: '1 người thiếu CCCD hoặc ngày sinh.', link: '/admin/registrations?missing_documents=true' },
  { key: 'flight_capacity', label: 'Đủ ghế máy bay hai chiều', done: false, required: true, detail: 'Chiều về chưa có chuyến', link: '/admin/flights' },
  { key: 'buses_assigned', label: 'Xếp xe cho người cần xe', done: false, required: true, detail: 'HN → Sân bay: còn 1 người', link: null },
  { key: 'emails_ok', label: 'Email gửi không lỗi', done: false, required: false, detail: '2 email gửi lỗi', link: null },
]

const DASHBOARD = {
  generated_at: '2026-09-13T02:00:00+00:00',
  event: {
    id: 1, code: 'TB2026', name: 'Team Building 2026', destination: 'Phú Quốc',
    start_date: '2026-10-15', end_date: '2026-10-17', status: 'allocation_processing',
    status_label: 'Đang phân bổ', registration_closes_at: '2026-09-25T10:00:00+00:00', is_published: false,
    next_statuses: [
      { status: 'information_published', label: 'Đã công bố thông tin', is_forward: true, notify_scope: 'participants' },
      { status: 'registration_closed', label: 'Đã đóng đăng ký', is_forward: false, notify_scope: 'participants' },
    ],
  },
  registrations: {
    total_users: 122, submitted: 104, not_submitted: 15, participating: 99, not_participating: 5,
    cancelled: 3, by_shift: { CA1: 38, CA2: 61 }, bus_demand_by_leg: { CITY_TO_AIRPORT: 72 },
    missing_flight_documents: 1,
  },
  teams: [
    { team_id: 1, code: 'IT-HN', name: 'Công nghệ HN', color: '#7c3aed', members: 20, submitted: 18, participating: 17, not_participating: 1, cancelled: 0, not_submitted: 2, response_rate: 0.9, participation_rate: 0.85 },
    { team_id: 2, code: 'HR', name: 'Nhân sự', color: null, members: 8, submitted: 8, participating: 8, not_participating: 0, cancelled: 0, not_submitted: 0, response_rate: 1, participation_rate: 1 },
    { team_id: null, code: null, name: 'Chưa gán team', color: null, members: 2, submitted: 0, participating: 0, not_participating: 0, cancelled: 0, not_submitted: 2, response_rate: 0, participation_rate: 0 },
  ],
  flights: [
    { direction: 'outbound', flights: 4, usable_capacity: 108, assigned: 99, unassigned: 0, remaining: 9, shortfall: 0 },
    { direction: 'return', flights: 0, usable_capacity: 0, assigned: 0, unassigned: 99, remaining: 0, shortfall: 99 },
  ],
  buses: [
    { trip_leg_id: 1, code: 'CITY_TO_AIRPORT', name: 'HN → Sân bay', direction: 'outbound', demand: 72, buses: 2, capacity: 90, assigned: 71, unassigned: 1, shortfall: 0 },
    { trip_leg_id: 2, code: 'AIRPORT_TO_HOTEL', name: 'Sân bay → Khách sạn', direction: 'outbound', demand: 0, buses: 0, capacity: 0, assigned: 0, unassigned: 0, shortfall: 0 },
  ],
  rooms: { participants: 99, assigned: 40, unassigned: 59, total_beds: 110, uncovered: 2 },
  gala: { configured: false, tables: 0, seats: 0, assigned: 0 },
  emails: { total: 30, queued: 1, sent: 27, failed: 2, by_template: {}, email_enabled: false },
  checklist: CHECKLIST,
  ready_to_publish: false,
  recent_activity: [
    { id: 9, action: 'event.status_changed', entity_type: 'event', entity_id: 1, actor_name: 'Trưởng BTC', reason: null, created_at: '2026-09-13T01:00:00+00:00' },
    { id: 8, action: 'flight_assignment.moved', entity_type: 'flight_assignment', entity_id: 4, actor_name: 'Trưởng BTC', reason: 'Đổi ca theo xin phép', created_at: '2026-09-12T10:00:00+00:00' },
    { id: 7, action: 'something.unknown', entity_type: 'x', entity_id: null, actor_name: null, reason: null, created_at: '2026-09-12T09:00:00+00:00' },
  ],
}

const EMPTY_DASHBOARD = {
  ...DASHBOARD,
  event: { ...DASHBOARD.event, status: 'completed', status_label: 'Đã kết thúc', next_statuses: [] },
  registrations: { ...DASHBOARD.registrations, participating: 0, missing_flight_documents: 0, by_shift: {}, bus_demand_by_leg: {} },
  teams: [],
  flights: [],
  buses: [],
  rooms: { participants: 0, assigned: 0, unassigned: 0, total_beds: 0, uncovered: 0 },
  gala: { configured: true, tables: 12, seats: 120, assigned: 0 },
  recent_activity: [],
}

const REGISTRATIONS = {
  items: [
    {
      id: 7, event_id: 1, user_id: 1, is_participating: true, not_participating_reason: null,
      shift: { id: 1, code: 'CA1', name: 'Ca 1' }, departure_location_id: 1, wish_note: null, companion_count: 0,
      status: 'submitted', submitted_at: '2026-09-11T15:35:48+00:00', cancelled_at: null, cancel_reason: null,
      penalty_applied: false, can_edit: false, agreed_terms_version: 'v1', has_consent: true,
      bus_needs: [{ trip_leg_id: 1, trip_leg_code: 'CITY_TO_AIRPORT', trip_leg_name: 'HN → Sân bay', needs_bus: true, pickup_point_id: 1, pickup_point_name: 'Keangnam', note: null }],
      user: { id: 1, employee_code: 'NV001', full_name: 'Trần Thanh Chi', email: 'chi@company.vn', phone: null, gender: 'female', team_id: 1, team_name: 'Team Alpha', work_location_id: 1, can_fly: false },
    },
    {
      id: 8, event_id: 1, user_id: 2, is_participating: false, not_participating_reason: 'Việc gia đình',
      shift: null, departure_location_id: null, wish_note: null, companion_count: 0,
      status: 'cancelled', submitted_at: '2026-09-10T15:35:48+00:00', cancelled_at: '2026-09-12T01:00:00+00:00', cancel_reason: 'Bận',
      penalty_applied: true, can_edit: false, agreed_terms_version: null, has_consent: false, bus_needs: [],
      user: { id: 2, employee_code: null, full_name: 'Lê Hữu Nam', email: 'nam@company.vn', phone: null, gender: 'male', team_id: null, team_name: null, work_location_id: null, can_fly: true },
    },
  ],
  total: 42, page: 1, page_size: 20,
}

function render(label, element, seed = () => {}, entry = '/') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  seed(queryClient)
  try {
    const html = renderToString(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[entry]}>
          <ToastProvider>{element}</ToastProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    console.log(`${label}: OK (${html.length} ký tự)`)
  } catch (error) {
    console.log(`${label}: LỖI -> ${error.message}`)
    console.log(String(error.stack).split('\n').slice(0, 6).join('\n'))
  }
}

render('Dashboard BTC — đang phân bổ', <DashboardPage />, (qc) => qc.setQueryData(QUERY_KEYS.dashboard, DASHBOARD))
render('Dashboard BTC — kỳ đã kết thúc, chưa có dữ liệu', <DashboardPage />, (qc) =>
  qc.setQueryData(QUERY_KEYS.dashboard, EMPTY_DASHBOARD),
)
render('Trang Phân bổ — 5 thẻ', <AllocationHubPage />, (qc) => qc.setQueryData(QUERY_KEYS.dashboard, DASHBOARD))
render('Trang Phân bổ — chưa có dữ liệu', <AllocationHubPage />, (qc) =>
  qc.setQueryData(QUERY_KEYS.dashboard, EMPTY_DASHBOARD),
)
render('Trang Phân bổ — đang tải', <AllocationHubPage />)

// Menu BTC: nhóm xổ/gập, riêng "Phân bổ" là một mục dẫn tới trang gom và sáng ở cả 5 màn hình con.
{
  globalThis.__SSR_IS_ADMIN__ = true
  const sidebar = (entry) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(QUERY_KEYS.activeEvent, DASHBOARD.event)
    return renderToString(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[entry]}>
          <ToastProvider>
            <AppLayout />
          </ToastProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }
  const check = (label, ok) => console.log(`${label}: ${ok ? 'OK' : 'LỖI -> không đúng mong đợi'}`)
  try {
    const onBuses = sidebar('/admin/buses')
    check('Menu BTC — không còn ô tra cứu và chuông trên cùng', !onBuses.includes('Tra cứu một người'))
    check('Menu BTC — ở trang Xe thì "Phân bổ" sáng, không xổ mục con', /aria-current="page"[^>]*>(<svg.*?<\/svg>)?Phân bổ/.test(onBuses) && !onBuses.includes('href="/admin/itinerary" class="relative'))
    check('Menu BTC — nhóm khác gập khi không chứa trang đang xem', !onBuses.includes('href="/admin/email-logs"'))
    // Thanh kỳ: 5 tab phân bổ chỉ có khi đang ở nhóm Phân bổ; sidebar không xổ nên link Phòng chỉ đến từ tab.
    check('Thanh kỳ — ở trang Xe có tab sang Phòng, tab Xe đang mở', onBuses.includes('aria-label="Phân bổ"') && onBuses.includes('href="/admin/rooms"') && /href="\/admin\/buses"[^>]*aria-current="page"|aria-current="page"[^>]*href="\/admin\/buses"/.test(onBuses))
    check('Thanh kỳ — trang Tổng quan không có tab phân bổ', !sidebar('/admin').includes('aria-label="Phân bổ"'))
    const onEmails = sidebar('/admin/email-logs')
    check('Menu BTC — nhóm chứa trang đang xem tự mở', onEmails.includes('href="/admin/email-logs"') && onEmails.includes('href="/admin/people"'))
  } catch (error) {
    console.log(`Menu BTC: LỖI -> ${error.message}`)
  }
  globalThis.__SSR_IS_ADMIN__ = false
}
render('Nút chuyển trạng thái', <StatusControl event={DASHBOARD.event} checklist={CHECKLIST} />)
render(
  'Nút chuyển trạng thái — kèm tình trạng ghế Gala',
  <StatusControl
    event={DASHBOARD.event}
    checklist={CHECKLIST}
    gala={{ configured: true, tables: 12, seats: 120, assigned: 20, selection_status: 'finalized', teams_missing: 7, participants: 99, unseated: 79 }}
  />,
)

render('Danh sách đăng ký', <RegistrationsPage />, (qc) => {
  qc.setQueryData(QUERY_KEYS.formOptions, OPTIONS)
  qc.setQueryData(QUERY_KEYS.registrations({ page: 1, page_size: 20 }), REGISTRATIONS)
})
render(
  'Danh sách đăng ký — lọc thiếu giấy tờ, trống',
  <RegistrationsPage />,
  (qc) => {
    qc.setQueryData(QUERY_KEYS.formOptions, OPTIONS)
    qc.setQueryData(
      QUERY_KEYS.registrations({ missing_documents: 'true', page: 1, page_size: 20 }),
      { items: [], total: 0, page: 1, page_size: 20 },
    )
  },
  '/admin/registrations?missing_documents=true',
)

const REMINDER_PREVIEW = {
  kind: 'missing_documents', label: 'Nhắc bổ sung giấy tờ', template: 'reminder_missing_documents',
  can_send: true, blocked_reason: null, cooldown_hours: 24, email_enabled: false, total: 3, sendable: 2,
  recipients: [
    { user_id: 1, full_name: 'Trần Thanh Chi', email: 'chi@company.vn', employee_code: 'NV001', team_name: 'Team Alpha', missing_fields: ['Số CCCD/Hộ chiếu'], last_reminded_at: null, recently_reminded: false },
    { user_id: 2, full_name: 'Lê Hữu Nam', email: 'nam@company.vn', employee_code: null, team_name: null, missing_fields: ['Ngày sinh', 'Số CCCD/Hộ chiếu'], last_reminded_at: '2026-09-10T01:00:00+00:00', recently_reminded: false },
    { user_id: 3, full_name: 'Đặng Quang Thắng', email: 'thang@company.vn', employee_code: 'NV003', team_name: 'Team Beta', missing_fields: ['Ngày sinh'], last_reminded_at: '2026-09-13T01:00:00+00:00', recently_reminded: true },
  ],
}

render('Hộp thoại nhắc thiếu giấy tờ', <ReminderDialog kind="missing_documents" onClose={() => {}} />, (qc) =>
  qc.setQueryData(QUERY_KEYS.reminders('missing_documents'), REMINDER_PREVIEW),
)
render('Hộp thoại nhắc đăng ký — đã đóng đăng ký, không còn ai', <ReminderDialog kind="not_registered" onClose={() => {}} />, (qc) =>
  qc.setQueryData(QUERY_KEYS.reminders('not_registered'), {
    ...REMINDER_PREVIEW, kind: 'not_registered', template: 'reminder_not_registered', can_send: false,
    blocked_reason: 'Chỉ nhắc đăng ký khi kỳ đang mở đăng ký.', email_enabled: true, total: 0, sendable: 0, recipients: [],
  }),
)
render('Hộp thoại nhắc — đang tải', <ReminderDialog kind="missing_documents" onClose={() => {}} />)
const OPEN_DASHBOARD = {
  ...DASHBOARD,
  event: { ...DASHBOARD.event, status: 'registration_open', status_label: 'Đang mở đăng ký' },
}
const PUBLISHED_DASHBOARD = {
  ...DASHBOARD,
  event: { ...DASHBOARD.event, status: 'information_published', status_label: 'Đã công bố thông tin', is_published: true },
  checklist: CHECKLIST.map((item) => ({ ...item, done: true, detail: null })),
  ready_to_publish: true,
  gala: { configured: true, tables: 12, seats: 120, assigned: 20, selection_status: 'open', teams_missing: 3, participants: 99, unseated: 79 },
}
// F8 · Figma v2 B1: dải trạng thái + con số phản hồi + nút nhắc chỉ có khi đang mở đăng ký.
render('F8 — Dashboard đang mở đăng ký', <DashboardPage />, (qc) => qc.setQueryData(QUERY_KEYS.dashboard, OPEN_DASHBOARD))
render('F8 — Dashboard đã công bố', <DashboardPage />, (qc) => qc.setQueryData(QUERY_KEYS.dashboard, PUBLISHED_DASHBOARD))
{
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(QUERY_KEYS.dashboard, OPEN_DASHBOARD)
  const html = renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ToastProvider>
          <DashboardPage />
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const expected = ['người đã phản hồi', 'Việc cần làm', 'Phân bổ', 'Theo team', 'Vừa xảy ra']
  const missing = expected.filter((text) => !html.includes(text))
  const remind = OPEN_DASHBOARD.registrations.not_submitted > 0 ? html.includes('Gửi nhắc') : true
  console.log(
    `F8 — Dashboard đủ 5 khối theo Figma: ${missing.length === 0 && remind ? 'OK' : `LỖI -> thiếu ${missing.join(', ') || 'nút Gửi nhắc'}`}`,
  )
}
render('Việc cần làm — đang mở đăng ký', <ActionCenter data={OPEN_DASHBOARD} onRemind={() => {}} />)
render('Việc cần làm — đã công bố, còn thiếu ghế Gala', <ActionCenter data={PUBLISHED_DASHBOARD} onRemind={() => {}} />)
render('Việc cần làm — không còn việc', <ActionCenter data={{ ...PUBLISHED_DASHBOARD, gala: { configured: false } }} onRemind={() => {}} />)
render('Email & Tibi (thẻ dashboard)', <SystemCard emails={DASHBOARD.emails} published={false} />)
render(
  'Việc cần làm — có yêu cầu huỷ chờ duyệt',
  <ActionCenter data={{ ...PUBLISHED_DASHBOARD, cancellations: { pending: 2, self_recent: 3 } }} onRemind={() => {}} />,
)
const pendingFirst = buildTasks({ ...PUBLISHED_DASHBOARD, cancellations: { pending: 2, self_recent: 0 } }, () => {})[0]
console.log(`Yêu cầu huỷ đứng đầu việc cần làm: ${pendingFirst.key === 'cancellation_requests' ? 'OK' : `LỖI -> ${pendingFirst.key}`}`)

const CANCELLATIONS = {
  items: [
    {
      id: 5, registration_id: 7, mode: 'request', status: 'pending', reason: 'Trùng lịch công tác',
      requested_at: '2026-09-14T02:00:00+00:00', decided_at: null, decision_note: null,
      penalty_applied: false, penalty_note: null, event_status: 'information_published',
      event_status_label: 'Đã công bố thông tin', after_deadline: true, decided_by_name: null, released: {},
      user: { id: 1, employee_code: 'NV001', full_name: 'Trần Thanh Chi', email: 'chi@company.vn', team_name: 'Team Alpha' },
    },
    {
      id: 4, registration_id: 8, mode: 'self', status: 'approved', reason: 'Việc gia đình',
      requested_at: '2026-09-12T02:00:00+00:00', decided_at: '2026-09-12T02:00:00+00:00', decision_note: null,
      penalty_applied: true, penalty_note: null, event_status: 'allocation_processing',
      event_status_label: 'Đang phân bổ', after_deadline: true, decided_by_name: null,
      released: { flights: ['VN1234 (Chiều đi)'], room: ['Phòng 801 – Sunset Beach Resort'], roles: ['Trưởng xe XE-01'] },
      user: { id: 2, employee_code: null, full_name: 'Lê Hữu Nam', email: 'nam@company.vn', team_name: null },
    },
  ],
  total: 2, page: 1, page_size: 20,
}

import('../src/pages/admin/CancellationsPage').then(({ default: CancellationsPage }) => {
  render('Huỷ đăng ký — chờ duyệt', <CancellationsPage />, (qc) =>
    qc.setQueryData(QUERY_KEYS.cancellations({ status: 'pending', page: 1, page_size: 20 }), CANCELLATIONS),
  )
  render(
    'Huỷ đăng ký — tất cả, trống',
    <CancellationsPage />,
    (qc) => qc.setQueryData(QUERY_KEYS.cancellations({ page: 1, page_size: 20 }), { items: [], total: 0, page: 1, page_size: 20 }),
    '/admin/cancellations?status=all',
  )
})

const LEADERLESS = { ...DASHBOARD.teams[0], leader_user_id: 5, leader_name: 'Trần Văn Huỷ', needs_leader: true }
const PARTICIPANTS_KEY = QUERY_KEYS.registrations({ is_participating: true, status: 'submitted', page_size: 200 })

render(
  'Việc cần làm — team mất Trưởng nhóm, có người đăng ký lại',
  <ActionCenter
    data={{ ...PUBLISHED_DASHBOARD, teams: [LEADERLESS], cancellations: { pending: 0, self_recent: 0, reregistered_recent: 2 } }}
    onRemind={() => {}}
    onAssignLeader={() => {}}
  />,
)
const leaderTask = buildTasks({ ...PUBLISHED_DASHBOARD, teams: [LEADERLESS] }, () => {}, () => {}).find(
  (task) => task.key === `team_leader_${LEADERLESS.team_id}`,
)
console.log(`Việc chỉ định Trưởng nhóm có nút mở hộp thoại: ${leaderTask?.actions.length === 1 ? 'OK' : 'LỖI -> thiếu'}`)

import('../src/pages/admin/dashboard/TeamTable').then(({ default: TeamTable }) => {
  render('Bảng team — cột Trưởng nhóm', <TeamTable teams={[LEADERLESS, ...DASHBOARD.teams.slice(1)]} onAssignLeader={() => {}} />)
})
import('../src/pages/admin/dashboard/TeamLeaderDialog').then(({ default: TeamLeaderDialog }) => {
  render('Hộp thoại chỉ định Trưởng nhóm', <TeamLeaderDialog team={LEADERLESS} onClose={() => {}} />, (qc) =>
    qc.setQueryData(PARTICIPANTS_KEY, REGISTRATIONS),
  )
})

import('../src/pages/admin/cancellations/CancellationDialogs').then(
  ({ ApproveCancellationDialog, RejectCancellationDialog, CancelOnBehalfDialog }) => {
    render('Hộp thoại duyệt huỷ', <ApproveCancellationDialog item={CANCELLATIONS.items[0]} onClose={() => {}} />)
    const leaderItem = {
      ...CANCELLATIONS.items[0],
      user: { ...CANCELLATIONS.items[0].user, id: 99, team_id: 1, is_team_leader: true },
    }
    render('Hộp thoại duyệt huỷ — người huỷ là Trưởng nhóm', <ApproveCancellationDialog item={leaderItem} onClose={() => {}} />, (qc) =>
      qc.setQueryData(PARTICIPANTS_KEY, REGISTRATIONS),
    )
    render('Hộp thoại từ chối huỷ', <RejectCancellationDialog item={CANCELLATIONS.items[0]} onClose={() => {}} />)
    render('Hộp thoại huỷ thay CBNV', <CancelOnBehalfDialog onClose={() => {}} />, (qc) =>
      qc.setQueryData(QUERY_KEYS.registrations({ is_participating: true, status: 'submitted', page_size: 200 }), REGISTRATIONS),
    )
  },
)

// Đang mở đăng ký: chỉ nhắc phản hồi + giấy tờ + email lỗi, chưa đẩy việc phân bổ lên.
const openKeys = buildTasks(OPEN_DASHBOARD, () => {}).map((task) => task.key).join(',')
console.log(
  `Lọc việc theo giai đoạn: ${openKeys === 'flight_documents,not_registered,emails_ok' ? 'OK' : `LỖI -> ${openKeys}`}`,
)

const EMAIL_LOGS = {
  items: [
    {
      id: 3, user_id: 1, to_email: 'binhd020@company.vn', template: 'reminder_missing_documents',
      template_label: 'Nhắc bổ sung giấy tờ', subject: '[TB2026] Nhắc bổ sung thông tin để xuất vé máy bay',
      body_preview: 'Chào Bình,\n\nBạn đã xác nhận tham gia Team Building…', status: 'failed',
      error_message: 'ConnectionRefusedError: [WinError 10061] refused | Không mở được kết nối tới SMTP_HOST:SMTP_PORT.',
      retry_count: 1, related_type: 'event', related_id: 1, sent_at: null,
      created_at: '2026-09-13T09:55:42+00:00', is_dev_only: false,
    },
    {
      id: 2, user_id: 2, to_email: 'vietmt231@gmail.com', template: 'reminder_missing_documents',
      template_label: 'Nhắc bổ sung giấy tờ', subject: '[TB2026] Nhắc bổ sung thông tin để xuất vé máy bay',
      body_preview: 'Chào Việt,', status: 'sent', error_message: null, retry_count: 0,
      related_type: 'event', related_id: 1, sent_at: '2026-09-13T10:02:03+00:00',
      created_at: '2026-09-13T10:02:02+00:00', is_dev_only: false,
    },
    {
      id: 1, user_id: 3, to_email: 'chi@company.vn', template: 'registration_confirmed',
      template_label: 'Xác nhận đăng ký', subject: '[TB2026] Đã nhận đăng ký tham gia của bạn',
      body_preview: null, status: 'queued', error_message: 'EMAIL_ENABLED=false: chỉ ghi log và lưu nội dung, chưa gửi thật.',
      retry_count: 0, related_type: 'registration', related_id: 7, sent_at: null,
      created_at: '2026-09-11T15:35:48+00:00', is_dev_only: true,
    },
    {
      id: 4, user_id: null, to_email: 'nam@company.vn', template: 'unknown_template',
      template_label: 'unknown_template', subject: 'Đang gửi', body_preview: 'x', status: 'queued',
      error_message: null, retry_count: 0, related_type: null, related_id: null, sent_at: null,
      created_at: '2026-09-13T10:05:00+00:00', is_dev_only: false,
    },
  ],
  total: 4, page: 1, page_size: 30,
}

const EMAIL_STATS = {
  total: 24, queued: 2, sent: 12, failed: 10, by_template: {},
  template_labels: { registration_confirmed: 'Xác nhận đăng ký', reminder_missing_documents: 'Nhắc bổ sung giấy tờ' },
  email_enabled: true,
}

render('Nhật ký email', <EmailLogsPage />, (qc) => {
  qc.setQueryData(QUERY_KEYS.emailLogs({ page: 1, page_size: 30 }), EMAIL_LOGS)
  qc.setQueryData(QUERY_KEYS.emailStats, EMAIL_STATS)
})
render(
  'Nhật ký email — lọc thư lỗi, trống, đang tắt gửi thật',
  <EmailLogsPage />,
  (qc) => {
    qc.setQueryData(QUERY_KEYS.emailLogs({ status: 'failed', page: 1, page_size: 30 }), { items: [], total: 0, page: 1, page_size: 30 })
    qc.setQueryData(QUERY_KEYS.emailStats, { ...EMAIL_STATS, failed: 0, email_enabled: false })
  },
  '/admin/email-logs?status=failed',
)
render('Chi tiết thư lỗi', <EmailDetailModal log={EMAIL_LOGS.items[0]} resending={false} onClose={() => {}} onResend={() => {}} />)
render('Chi tiết thư chỉ ghi log', <EmailDetailModal log={EMAIL_LOGS.items[2]} resending={false} onClose={() => {}} onResend={() => {}} />)
