import { renderToString } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { ToastProvider } from '../src/context/ToastContext'
import { QUERY_KEYS } from '../src/utils/constants'
import MyJourneyPage from '../src/pages/user/MyJourneyPage'
import LedBusesPanel from '../src/pages/user/journey/LedBusesPanel'
import BusPassengersModal from '../src/pages/user/journey/BusPassengersModal'
import SchedulePage from '../src/pages/user/SchedulePage'
import { EVENT, REGISTRATION } from './fixtures.js'

const BASE = {
  event: {
    id: 1, code: 'TB2026', name: 'Team Building 2026', status: 'information_published',
    destination: 'Phú Quốc', start_date: '2026-10-15', end_date: '2026-10-17', is_published: true,
  },
  profile: {
    user_id: 1, full_name: 'Nguyễn Văn Đi', display_name: null, employee_code: 'NV001',
    avatar_url: null, phone: '0911000111', team: { id: 1, name: 'Công nghệ HN', color: '#7c3aed' },
  },
  registration: {
    status: 'submitted', is_participating: true, requested_shift_code: 'CA1', requested_shift_name: 'Ca 1',
  },
  itinerary: [
    { id: 1, day_date: '2026-10-15', start_time: '04:30', end_time: null, title: 'Tập trung tại điểm đón', description: null, location: 'Theo xe đã phân công', audience: 'all' },
    { id: 2, day_date: '2026-10-15', start_time: '06:30', end_time: '08:40', title: 'Bay HAN – PQC', description: null, location: 'Nội Bài', audience: 'CA1' },
    { id: 3, day_date: '2026-10-16', start_time: '18:30', end_time: null, title: 'Gala Dinner', description: 'Dress code: trắng', location: 'Sảnh Pearl', audience: 'all' },
    { id: 4, day_date: '2026-10-15', start_time: '11:30', end_time: '11:45', title: 'Tập trung theo xe', description: 'Xe của bạn: XE-01 · 29B-123.45.', location: 'Toà nhà Keangnam', audience: 'all', trip_leg_id: 1, is_personal: true },
    // Mốc hệ thống sinh cho người tự đi: không có id, phải render được bình thường.
    { id: null, day_date: '2026-10-15', start_time: '12:00', end_time: null, title: 'Tự di chuyển ra sân bay', description: 'Bạn không đăng ký xe của Ban tổ chức ở chặng HN → Sân bay.', location: 'HAN', audience: 'all', trip_leg_id: 1, is_personal: true },
  ],
  announcements: [
    { id: 1, title: 'Đổi giờ tập trung xe XE-01', content: '**Có mặt sớm 15 phút**.\n- Mang CCCD', severity: 'urgent', published_at: '2026-09-12T06:00:00+00:00' },
    { id: 2, title: 'Chào mừng', content: 'Nội dung chung', severity: 'info', published_at: '2026-09-10T00:00:00+00:00' },
  ],
}

const FULL = {
  ...BASE,
  flights: {
    outbound: { flight_code: 'VN1234', airline: 'Vietnam Airlines', direction: 'outbound', shift_code: 'CA1', departure_airport: 'HAN', arrival_airport: 'PQC', departure_time: '2026-10-15T06:30:00+00:00', arrival_time: '2026-10-15T08:40:00+00:00', seat_number: '12A', ticket_code: null },
    return: { flight_code: 'VN1235', airline: 'Vietnam Airlines', direction: 'return', shift_code: 'CA1', departure_airport: 'PQC', arrival_airport: 'HAN', departure_time: '2026-10-17T15:00:00+00:00', arrival_time: '2026-10-17T17:10:00+00:00', seat_number: null, ticket_code: 'ABC123' },
  },
  buses: [
    {
      trip_leg: { id: 1, code: 'CITY_TO_AIRPORT', name: 'HN → Sân bay', direction: 'outbound', leg_date: '2026-10-15', display_order: 1 },
      bus_id: 11, bus_code: 'XE-01', plate_number: '29B-123.45', gather_time: '2026-10-15T04:30:00+00:00', departure_time: '2026-10-15T04:45:00+00:00',
      pickup_point: { name: 'Toà nhà Keangnam', address: 'Phạm Hùng', map_url: 'javascript:alert(1)' },
      dropoff_point: 'Sân bay Nội Bài', leader: { name: 'Lê Trưởng Xe', phone: '0933 000 333' }, driver: null, linked_flight_code: 'VN1234',
    },
    {
      trip_leg: { id: 3, code: 'HOTEL_TO_AIRPORT', name: 'Khách sạn → Sân bay', direction: 'return', leg_date: '2026-10-17', display_order: 3 },
      bus_id: 17, bus_code: 'XE-07', plate_number: null, gather_time: null, departure_time: null,
      pickup_point: null, dropoff_point: null, leader: null, driver: null, linked_flight_code: null,
    },
  ],
  led_buses: [],
  accommodation: {
    hotel_name: 'Sunset Beach Resort', address: 'Trần Hưng Đạo, Phú Quốc', phone: '0297 3999 888', map_url: null,
    check_in_at: '2026-10-15T07:00:00+00:00', check_out_at: '2026-10-17T05:00:00+00:00',
    room_number: '1204', room_type: 'twin', floor: '12', is_room_captain: true,
    roommates: [{ full_name: 'Trần Văn Cùng', phone: '0922000222', team_name: 'Công nghệ HN', is_room_captain: false }],
  },
  gala: { name: 'Gala Dinner', venue: 'Sảnh Pearl', starts_at: '2026-10-16T11:30:00+00:00', table_code: 'B07', table_name: 'Bàn Công nghệ', seat_number: 3 },
  pending: [],
  pending_reasons: {},
}

const NOT_PUBLISHED = {
  ...BASE,
  event: { ...BASE.event, status: 'allocation_processing', is_published: false },
  flights: { outbound: null, return: null },
  buses: [],
  accommodation: null,
  gala: null,
  pending: ['flights', 'buses', 'accommodation', 'gala'],
  pending_reasons: { flights: 'not_published', buses: 'not_published', accommodation: 'not_published', gala: 'not_published' },
}

const PARTIAL = {
  ...FULL,
  flights: { ...FULL.flights, return: null },
  accommodation: null,
  pending: ['flights', 'accommodation'],
  pending_reasons: { flights: 'not_assigned', accommodation: 'not_assigned' },
}

/**
 * Trưởng xe: một xe trùng xe mình đi (nút nằm trên thẻ xe đó) và một xe mình không đi
 * (khối "Xe bạn phụ trách"). Bắt lỗi khớp nhầm bus_id làm mất nút hoặc lặp thẻ.
 */
const BUS_LEADER = {
  ...FULL,
  led_buses: [
    {
      bus_id: 11, bus_code: 'XE-01', plate_number: '29B-123.45',
      trip_leg: { id: 1, code: 'CITY_TO_AIRPORT', name: 'HN → Sân bay', direction: 'outbound', leg_date: '2026-10-15', display_order: 1 },
      gather_time: '2026-10-15T04:30:00+00:00', departure_time: '2026-10-15T04:45:00+00:00',
      pickup_point: { name: 'Toà nhà Keangnam', address: 'Phạm Hùng', map_url: 'javascript:alert(1)' },
      linked_flight_code: 'VN1234', capacity: 45, passenger_count: 38,
    },
    {
      bus_id: 12, bus_code: 'XE-02', plate_number: null,
      trip_leg: { id: 1, code: 'CITY_TO_AIRPORT', name: 'HN → Sân bay', direction: 'outbound', leg_date: '2026-10-15', display_order: 1 },
      gather_time: null, departure_time: null, pickup_point: null,
      linked_flight_code: null, capacity: 29, passenger_count: 0,
    },
  ],
}

const NOT_PARTICIPATING = {
  ...NOT_PUBLISHED,
  registration: null,
  itinerary: [],
  announcements: [],
  pending_reasons: { flights: 'not_participating', buses: 'not_participating', accommodation: 'not_participating', gala: 'not_participating' },
}

/**
 * Ca 2 (bay tối): lịch đã lọc theo ca — tập trung 17:15, bay 19:15, nhận phòng 22:00.
 * Bắt lỗi gộp nhầm: hộp phòng phải nằm ở mốc 22:00 (sau giờ hạ cánh), không phải 09:30;
 * xe/bay phải gộp đúng mốc CA2, không chui vào mốc CA1 hay "Tiệc chào mừng".
 */
const CA2_ITINERARY = [
  { id: 4, day_date: '2026-10-15', start_time: '12:00', end_time: '13:30', title: 'Ăn trưa', description: null, location: 'Nhà hàng Ocean', audience: 'all' },
  { id: 5, day_date: '2026-10-15', start_time: '15:00', end_time: '17:30', title: 'Team Building bãi biển', description: null, location: 'Bãi Trường', audience: 'all' },
  { id: 23, day_date: '2026-10-15', start_time: '17:15', end_time: '17:30', title: 'Tập trung tại điểm đón', description: null, location: 'Theo xe đã phân công', audience: 'CA2' },
  { id: 6, day_date: '2026-10-15', start_time: '19:00', end_time: '21:00', title: 'Tiệc chào mừng', description: null, location: 'Nhà hàng Ocean', audience: 'all' },
  { id: 24, day_date: '2026-10-15', start_time: '19:15', end_time: '21:25', title: 'Chuyến bay HAN – PQC', description: null, location: 'Sân bay Nội Bài', audience: 'CA2' },
  { id: 25, day_date: '2026-10-15', start_time: '22:00', end_time: '22:30', title: 'Nhận phòng khách sạn', description: null, location: 'Sunset Beach Resort', audience: 'CA2' },
  { id: 28, day_date: '2026-10-15', start_time: '22:30', end_time: '23:30', title: 'Tiệc chào mừng (ca 2)', description: null, location: 'Nhà hàng Ocean', audience: 'CA2' },
  { id: 10, day_date: '2026-10-16', start_time: '18:30', end_time: '22:00', title: 'Gala Dinner & Vinh danh', description: null, location: 'Sảnh Pearl', audience: 'all' },
  { id: 12, day_date: '2026-10-17', start_time: '07:00', end_time: '08:30', title: 'Ăn sáng và trả phòng', description: null, location: 'Sunset Beach Resort', audience: 'all' },
  { id: 26, day_date: '2026-10-17', start_time: '16:45', end_time: '17:00', title: 'Tập trung ra sân bay', description: null, location: 'Sảnh khách sạn', audience: 'CA2' },
  { id: 27, day_date: '2026-10-17', start_time: '19:30', end_time: '21:40', title: 'Chuyến bay PQC – HAN', description: null, location: 'Sân bay Phú Quốc', audience: 'CA2' },
]

const CA2_EVENING = {
  ...FULL,
  registration: {
    status: 'submitted', is_participating: true, requested_shift_code: 'CA2', requested_shift_name: 'Ca 2 – bay chiều',
  },
  flights: {
    outbound: { flight_code: 'VN1250', airline: 'Vietnam Airlines', direction: 'outbound', shift_code: 'CA2', departure_airport: 'HAN', arrival_airport: 'PQC', departure_time: '2026-10-15T12:15:00+00:00', arrival_time: '2026-10-15T14:25:00+00:00', seat_number: '22B', ticket_code: null },
    return: { flight_code: 'VN1251', airline: 'Vietnam Airlines', direction: 'return', shift_code: 'CA2', departure_airport: 'PQC', arrival_airport: 'HAN', departure_time: '2026-10-17T12:30:00+00:00', arrival_time: '2026-10-17T14:40:00+00:00', seat_number: null, ticket_code: null },
  },
  buses: [
    {
      trip_leg: { id: 1, code: 'CITY_TO_AIRPORT', name: 'HN/HCM → Sân bay', direction: 'outbound', leg_date: '2026-10-15', display_order: 1 },
      bus_id: 13, bus_code: 'XE-06', plate_number: '29B-151.67', gather_time: '2026-10-15T05:54:00+00:00', departure_time: '2026-10-15T07:54:00+00:00',
      pickup_point: { name: 'Trụ sở Hoàn Kiếm', address: 'Hoàn Kiếm, Hà Nội', map_url: null },
      dropoff_point: 'Sân bay Nội Bài', leader: { name: 'Ngô Phương Linh', phone: '0933 000 444' }, driver: null, linked_flight_code: 'VN1250',
    },
  ],
  led_buses: [
    {
      bus_id: 6, bus_code: 'XE-06', plate_number: '29B-560.82',
      trip_leg: { id: 2, code: 'AIRPORT_TO_HOTEL', name: 'Sân bay Phú Quốc → Khách sạn', direction: 'outbound', leg_date: '2026-10-15', display_order: 2 },
      gather_time: '2026-10-15T14:35:00+00:00', departure_time: '2026-10-15T14:55:00+00:00',
      pickup_point: null, linked_flight_code: 'VN1250', capacity: 45, passenger_count: 38,
    },
  ],
  itinerary: CA2_ITINERARY,
}

function render(label, element, journey, registration = REGISTRATION) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  queryClient.setQueryData(QUERY_KEYS.activeEvent, { ...EVENT, is_published: journey.event.is_published })
  queryClient.setQueryData(QUERY_KEYS.ledBuses, [])
  queryClient.setQueryData(QUERY_KEYS.myRegistration, registration)
  queryClient.setQueryData(QUERY_KEYS.journey, journey)
  try {
    const html = renderToString(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ToastProvider>{element}</ToastProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    // Link bản đồ `javascript:` do dữ liệu nhập vào phải bị chặn, không được lọt ra href.
    if (html.includes('javascript:')) throw new Error('href javascript: lọt ra HTML')
    console.log(`${label}: OK (${html.length} ký tự)`)
  } catch (error) {
    console.log(`${label}: LỖI -> ${error.message}`)
    console.log(String(error.stack).split('\n').slice(0, 6).join('\n'))
  }
}

render('My Journey — đã công bố, xếp đủ', <MyJourneyPage />, FULL)
render('My Journey — chưa công bố', <MyJourneyPage />, NOT_PUBLISHED)
render('My Journey — xếp chưa đủ', <MyJourneyPage />, PARTIAL)
render('My Journey — Trưởng xe, 2 xe phụ trách', <MyJourneyPage />, BUS_LEADER)
render('My Journey — Ca 2 bay tối, Trưởng xe chặng về', <MyJourneyPage />, CA2_EVENING)
render('My Journey — chưa đăng ký', <MyJourneyPage />, NOT_PARTICIPATING, null)
const CANCELLED = { ...REGISTRATION, status: 'cancelled', can_edit: false, cancel_policy: null }
render('My Journey — đã huỷ, còn đăng ký lại được', <MyJourneyPage />, NOT_PARTICIPATING, { ...CANCELLED, reregister_allowed: true })
render('My Journey — đã huỷ sau công bố', <MyJourneyPage />, NOT_PARTICIPATING, { ...CANCELLED, reregister_allowed: false })
render('Lịch trình — có dữ liệu', <SchedulePage />, FULL)
render('Lịch trình — trống', <SchedulePage />, NOT_PARTICIPATING, null)

// F4: dữ liệu Trưởng xe độc lập với đăng ký và /journey/me của F6.
const flatLedBus = {
  id: 71, bus_code: 'XE-F4', trip_leg_name: 'Khách sạn → Sân bay', capacity: 29,
  assigned_count: 1, gather_time: '2026-10-17T08:00:00+00:00', plate_number: '29B-123.45',
  pickup_point_name: 'Sảnh khách sạn', driver_name: 'Anh Hùng', driver_phone: '0988111222',
}
function checkF4Leader(label, element, seed, verify) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  seed(qc)
  const html = renderToString(<QueryClientProvider client={qc}><MemoryRouter><ToastProvider>{element}</ToastProvider></MemoryRouter></QueryClientProvider>)
  verify(html)
  console.log(`${label}: OK (${html.length} ký tự)`)
}
checkF4Leader('F4 — Trưởng xe không có đăng ký vẫn có thẻ xe', <LedBusesPanel event={{ is_published: true }} onOpenPassengers={() => {}} />, (qc) => qc.setQueryData(QUERY_KEYS.ledBuses, [flatLedBus]), (html) => {
  if (!html.includes('XE-F4') || !html.includes('Danh sách hành khách')) throw new Error('Thiếu thẻ Trưởng xe độc lập')
})
checkF4Leader('F4 — trước công bố không lộ thẻ xe dù có cache', <LedBusesPanel event={{ is_published: false }} onOpenPassengers={() => {}} />, (qc) => qc.setQueryData(QUERY_KEYS.ledBuses, [flatLedBus]), (html) => {
  if (html.includes('XE-F4')) throw new Error('Lộ xe trước công bố')
})
checkF4Leader('F4 — không lặp xe đã có trong timeline F6', <LedBusesPanel event={{ is_published: true }} representedBusIds={[71]} onOpenPassengers={() => {}} />, (qc) => qc.setQueryData(QUERY_KEYS.ledBuses, [flatLedBus]), (html) => {
  if (html.includes('XE-F4')) throw new Error('Lặp thẻ xe F6')
})
checkF4Leader('F4 — hành khách Trưởng xe chỉ đọc, số đếm từ API', <BusPassengersModal bus={flatLedBus} onClose={() => {}} />, (qc) => qc.setQueryData(QUERY_KEYS.busPassengers(71), [{ assignment_id: 1, full_name: 'Hành khách mẫu', team_name: 'Công nghệ', phone: '0912345678', pickup_point_name: 'Sảnh khách sạn' }]), (html) => {
  if (!html.includes('Hành khách mẫu') || !html.includes('tel:0912345678')) throw new Error('Thiếu hành khách hoặc gọi điện')
  if (html.includes('Bỏ xếp xe') || html.includes('đã có mặt')) throw new Error('Lẫn chức năng ngoài quyền/API Trưởng xe')
})

checkF4Leader('F4 — xe phụ trách chưa có giờ không mất khi F6 bỏ qua timeline', <MyJourneyPage />, (qc) => {
  qc.setQueryData(QUERY_KEYS.activeEvent, { ...EVENT, is_published: true })
  qc.setQueryData(QUERY_KEYS.myRegistration, null)
  qc.setQueryData(QUERY_KEYS.journey, { ...BUS_LEADER, led_buses: [BUS_LEADER.led_buses[0], { ...BUS_LEADER.led_buses[1], trip_leg: { ...BUS_LEADER.led_buses[1].trip_leg, leg_date: null } }] })
  qc.setQueryData(QUERY_KEYS.ledBuses, [{ ...flatLedBus, id: 12, bus_code: 'XE-02', gather_time: null }])
}, (html) => {
  if (!html.includes('aria-label="Xe bạn phụ trách"') || !html.includes('XE-02')) throw new Error('Mất xe Trưởng xe chưa có giờ')
})

checkF4Leader('F4 — lỗi quyền không lộ hành khách còn trong cache', <BusPassengersModal bus={flatLedBus} onClose={() => {}} />, (qc) => {
  const key = QUERY_KEYS.busPassengers(71)
  qc.setQueryData(key, [{ assignment_id: 1, full_name: 'Tên hành khách trong cache', phone: '0912345678' }])
  qc.getQueryCache().find({ queryKey: key }).setState({ status: 'error', error: Object.assign(new Error('Bạn không phụ trách xe này.'), { status: 403 }) })
}, (html) => {
  if (html.includes('Tên hành khách trong cache') || html.includes('tel:0912345678')) throw new Error('Lộ dữ liệu cache sau khi API từ chối quyền')
  if (!html.includes('Bạn không phụ trách xe này.')) throw new Error('Thiếu lỗi quyền')
})
