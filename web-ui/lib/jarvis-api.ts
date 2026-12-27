export type ProfileItem = {
  key_name: string
  category: string
  value_text: string
  updated_at?: string
}

export type MemoryItem = {
  id: number
  fact: string
  tags?: string
  created_at?: string
  has_vector?: boolean
}

export type AlarmItem = {
  id: number
  time_hhmm: string
  weekdays?: string
  label: string
  enabled: number | boolean
}

export type ReminderItem = {
  id: number
  text: string
  trigger_at: number
  trigger_str?: string
}

export type ScheduledActionItem = {
  id: number
  command_text: string
  trigger_at: number
  trigger_str?: string
}

export type DeferredNotificationItem = {
  id: number
  source: string
  text: string
  created_at?: string
}

export type RecentTurnItem = {
  role: string
  text: string
  ts: number
}

export type SkillItem = {
  id: number
  slug: string
  title: string
  description?: string
  triggers?: string[]
  enabled: number | boolean
  hit_count?: number
  created_at?: string
}

export type HomeSnapshot = {
  ha_online: boolean
  temperature: number | null
  condition: string
  active_devices: number
  city?: string
}

export type JarvisUiState = {
  health: {
    status: string
    alarm_ringing: boolean
    night_mode: boolean
    dnd_mode: boolean
    cinema_mode: boolean
    telegram_configured: boolean
    pending_scheduled_actions: number
    pending_deferred_notifications: number
  }
  system: {
    load_1m: number | null
    mem_used_pct: number | null
    mem_avail_gb: number | null
    disk_used_pct: number | null
    disk_free_gb: number | null
  }
  services: Record<string, boolean>
  home?: HomeSnapshot
  modes: {
    night_mode: boolean
    night_manual: boolean
    night_auto: boolean
    dnd_mode: boolean
    dnd_manual: boolean
    dnd_off_override: boolean
    cinema_mode: boolean
    calendar_ics_url: string
  }
  focus: {
    active: boolean
    remaining_sec: number
    label: string
  }
  profile: ProfileItem[]
  memories: MemoryItem[]
  memories_with_vectors: number
  pronunciations: Record<string, string>
  artist_aliases?: ArtistAliasItem[]
  backups?: BackupItem[]
  frigate_watches?: FrigateWatchItem[]
  alarms: AlarmItem[]
  all_alarms?: AlarmItem[]
  reminders: ReminderItem[]
  scheduled_actions: ScheduledActionItem[]
  deferred_notifications: DeferredNotificationItem[]
  recent_turns: RecentTurnItem[]
  skills: SkillItem[]
  media?: MediaState
  guard?: GuardState
  routines?: VoiceRoutineItem[]
  liked_tracks?: { id: number; artist: string; title: string }[]
  adaptive_wake?: AdaptiveWakeState
  voice_profiles?: VoiceProfileItem[]
  guest_guard?: boolean
  _mock?: boolean
}

export type HaEntityOption = {
  entity_id: string
  name: string
  state: string
}

export type HaSyncResult = {
  ok: boolean
  latency_ms?: number
  states_count?: number
  error?: string
  entities?: {
    satellites: HaEntityOption[]
    weathers: HaEntityOption[]
    persons: HaEntityOption[]
    todos: HaEntityOption[]
    devices: HaEntityOption[]
  }
}

export type JarvisSettings = Record<string, string | number | boolean>

export type FlashInfo = {
  firmware_available: boolean
  firmware_filename: string | null
  firmware_size: number
  server_ports: string[]
  saved_board: string
}

export const mockUiState: JarvisUiState = {
  health: {
    status: 'ok',
    alarm_ringing: false,
    night_mode: false,
    dnd_mode: false,
    cinema_mode: false,
    telegram_configured: true,
    pending_scheduled_actions: 0,
    pending_deferred_notifications: 0,
  },
  system: {
    load_1m: 0.42,
    mem_used_pct: 42,
    mem_avail_gb: 8.4,
    disk_used_pct: 38,
    disk_free_gb: 68,
  },
  services: {
    'Home Assistant': true,
    'TTS-шлюз (F5)': true,
    'Piper TTS': true,
    'GigaAM ASR': true,
    'Music Assistant': true,
    'Telegram Bot': true,
  },
  home: {
    ha_online: true,
    temperature: -7,
    condition: 'cloudy',
    active_devices: 3,
    city: 'Москва',
  },
  modes: {
    night_mode: false,
    night_manual: false,
    night_auto: true,
    dnd_mode: false,
    dnd_manual: false,
    dnd_off_override: false,
    cinema_mode: false,
    calendar_ics_url: '',
  },
  focus: { active: false, remaining_sec: 0, label: '' },
  profile: [
    { key_name: 'preferred_name', category: 'identity', value_text: 'Artrax' },
    { key_name: 'city', category: 'location', value_text: 'Москва' },
  ],
  memories: [
    { id: 1, fact: 'Предпочитает краткие ответы по вечерам.', has_vector: true },
    { id: 2, fact: 'Свет в гостиной приглушается после 22:00.', has_vector: true },
  ],
  memories_with_vectors: 2,
  pronunciations: { Artrax: 'а+ртракс', Jarvis: 'джарвис' },
  alarms: [{ id: 1, time_hhmm: '07:00', weekdays: '1,2,3,4,5', label: 'Утренний бриф', enabled: 1 }],
  all_alarms: [{ id: 1, time_hhmm: '07:00', weekdays: '1,2,3,4,5', label: 'Утренний бриф', enabled: 1 }],
  reminders: [],
  scheduled_actions: [],
  deferred_notifications: [],
  recent_turns: [],
  skills: [],
  _mock: true,
}

async function apiJson<T>(path: string, init: RequestInit = {}, fallback?: T): Promise<T> {
  try {
    const response = await fetch(path, {
      credentials: 'include',
      ...init,
      headers: { 'Content-Type': 'application/json', ...init.headers },
    })
    if (!response.ok) {
      if (fallback !== undefined && (response.status === 404 || response.status >= 500)) {
        return fallback
      }
      const errJson = await response.json().catch(() => ({}))
      throw new Error((errJson as { error?: string }).error || `HTTP ${response.status}`)
    }
    return (await response.json()) as T
  } catch (err) {
    if (fallback !== undefined) return fallback
    throw err
  }
}

export const getAuthStatus = () =>
  apiJson<{ required: boolean; authenticated: boolean }>('/api/auth/status', { method: 'GET' }, { required: false, authenticated: true })

export const loginPin = (pin: string) =>
  apiJson<{ ok: boolean; error?: string }>('/api/auth/login', { method: 'POST', body: JSON.stringify({ pin }) })

export const getUiState = () =>
  apiJson<JarvisUiState>('/api/ui/state', { method: 'GET', cache: 'no-store' }, mockUiState)

export const setModes = (payload: { night_mode?: boolean; night_auto?: boolean; dnd_mode?: boolean; cinema_mode?: boolean }) =>
  apiJson<{ ok: boolean; night_mode: boolean; night_auto: boolean; dnd_mode: boolean }>(
    '/api/ui/modes',
    { method: 'POST', body: JSON.stringify(payload) },
  )

export const flushDndBuffer = () =>
  apiJson<{ ok: boolean; count: number; items: { source: string; text: string }[] }>('/api/dnd/flush', { method: 'POST', body: '{}' })

export const sendTelegramTest = (text: string) =>
  apiJson<{ sent: boolean; reason: string }>('/api/telegram/send', { method: 'POST', body: JSON.stringify({ text }) })

export const upsertProfile = (key_name: string, value_text: string, category = 'manual') =>
  apiJson<{ ok: boolean }>('/api/ui/profile', { method: 'POST', body: JSON.stringify({ key_name, value_text, category }) })

export const deleteProfile = (key_name: string) =>
  apiJson<{ ok: boolean }>(`/api/ui/profile/${encodeURIComponent(key_name)}`, { method: 'DELETE' })

export const addMemory = (fact: string) =>
  apiJson<{ id: number; fact: string }>('/api/memories/add', { method: 'POST', body: JSON.stringify({ fact }) })

export const deleteMemory = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/ui/memories/${id}`, { method: 'DELETE' })

export const addPronunciation = (word: string, pronunciation: string) =>
  apiJson<{ ok: boolean; error?: string }>('/api/ui/pronunciations', { method: 'POST', body: JSON.stringify({ word, pronunciation }) })

export const deletePronunciation = (word: string) =>
  apiJson<{ ok: boolean; error?: string }>('/api/ui/pronunciations/delete', { method: 'POST', body: JSON.stringify({ word }) })

export const saveCalendarIcs = (ics_url: string) =>
  apiJson<{ ok: boolean; ics_url: string }>('/api/ui/calendar', { method: 'POST', body: JSON.stringify({ ics_url }) })

export const createAlarm = (time_hhmm: string, label: string, weekdays = '') =>
  apiJson<{ ok: boolean; error?: string }>('/api/ui/alarms', { method: 'POST', body: JSON.stringify({ time_hhmm, label, weekdays }) })

export const toggleAlarm = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/ui/alarms/${id}/toggle`, { method: 'POST' })

export const deleteAlarm = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/ui/alarms/${id}`, { method: 'DELETE' })

export const deleteReminder = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/ui/reminders/${id}`, { method: 'DELETE' })

export const deleteScheduledAction = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/ui/actions/${id}`, { method: 'DELETE' })

export const createSkill = (prompt: string) =>
  apiJson<{ ok: boolean; message: string }>('/api/skills/create', { method: 'POST', body: JSON.stringify({ prompt }) })

export const toggleSkill = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/skills/${id}/toggle`, { method: 'POST' })

export const deleteSkill = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/skills/${id}`, { method: 'DELETE' })

export const getSettings = () =>
  apiJson<{ ok: boolean; settings: JarvisSettings }>('/api/settings', { method: 'GET', cache: 'no-store' })

export const saveSettings = (settings: Record<string, unknown>) =>
  apiJson<{ ok: boolean; settings?: JarvisSettings }>('/api/settings', { method: 'POST', body: JSON.stringify(settings) })

export const testHaConnection = (ha_url?: string, ha_token?: string) =>
  apiJson<HaSyncResult>('/api/settings/test-ha', { method: 'POST', body: JSON.stringify({ ha_url, ha_token }) })

export const testLlmConnection = (payload: Record<string, unknown>) =>
  apiJson<{ ok: boolean; latency_ms?: number; reply?: string; error?: string }>('/api/settings/test-llm', { method: 'POST', body: JSON.stringify(payload) })

export const testProxyConnection = (payload: Record<string, unknown>) =>
  apiJson<{ ok: boolean; exit_ip?: string; latency_ms?: number; error?: string; parsed?: Record<string, unknown> }>(
    '/api/settings/test-proxy',
    { method: 'POST', body: JSON.stringify(payload) },
  )

export const detectTelegramChatId = (tg_bot_token?: string) =>
  apiJson<{ ok: boolean; chat_id?: string; bot_username?: string; error?: string }>(
    '/api/settings/detect-telegram',
    { method: 'POST', body: JSON.stringify({ tg_bot_token }) },
  )

export async function synthesizeTtsPreview(text: string, voice: string): Promise<Blob> {
  const resp = await fetch('/api/settings/test-tts', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, voice }),
  })
  if (!resp.ok) {
    throw new Error(`TTS HTTP ${resp.status}`)
  }
  return await resp.blob()
}

export const getFlashInfo = () =>
  apiJson<FlashInfo>(
    '/api/flash/info',
    { method: 'GET', cache: 'no-store' },
    { firmware_available: false, firmware_filename: null, firmware_size: 0, server_ports: [], saved_board: 'ESP32-S3-Korvo-2' },
  )


export type ManagedServerItem = {
  id: number
  name: string
  host: string
  port: number
  username: string
  auth_type: string
  has_secret: boolean
  last_status: string
  last_summary: string
  last_checked_at: string
  created_at: string
}

export const getManagedServers = () =>
  apiJson<{ ok: boolean; servers: ManagedServerItem[] }>('/api/servers', { method: 'GET', cache: 'no-store' }, { ok: true, servers: [] })

export const saveManagedServer = (payload: {
  name: string
  host: string
  port: number
  username: string
  secret: string
  auth_type?: string
}) => apiJson<{ ok: boolean; server?: ManagedServerItem; error?: string }>('/api/servers', { method: 'POST', body: JSON.stringify(payload) })

export const testManagedServer = (payload: {
  name: string
  host: string
  port: number
  username: string
  secret: string
  auth_type?: string
}) =>
  apiJson<{
    ok: boolean
    status: string
    spoken_summary: string
    detailed_report: string
    error?: string
  }>('/api/servers/test', { method: 'POST', body: JSON.stringify(payload) })

export const deleteManagedServer = (id: number) =>
  apiJson<{ ok: boolean }>(`/api/servers/${id}`, { method: 'DELETE' })

export const checkManagedServer = (id: number) =>
  apiJson<{
    ok: boolean
    status: string
    alerts?: string[]
    spoken_summary: string
    detailed_report: string
    servers?: ManagedServerItem[]
  }>(`/api/servers/${id}/check`, { method: 'POST', body: '{}' })


export type MediaState = {
  entity_id: string
  state: string
  title: string
  artist: string
  album?: string
  thumb?: string
  up_next?: { artist?: string; title?: string } | null
  volume_pct: number
}

export type GuardState = {
  enabled: boolean
  threshold_db: number
  noise_db: number | null
}

export type RoutineStepItem = {
  kind: 'command' | 'ha_service' | 'speak' | 'telegram' | 'delay' | string
  text?: string
  label?: string
  seconds?: number
  domain?: string
  service?: string
  data?: Record<string, unknown>
}

export type VoiceRoutineItem = {
  id: number
  title: string
  trigger_type: string
  trigger_json: string
  trigger?: Record<string, unknown>
  action_text: string
  steps?: RoutineStepItem[]
  enabled: number | boolean
  last_fired_key?: string
}

export type RoutineStructuredPayload = {
  title: string
  trigger_type: 'phrase' | 'cron' | 'state'
  trigger_json: string
  action_text?: string
  steps: RoutineStepItem[]
  enabled?: boolean
}

export const controlMedia = (action: string, volume_pct?: number) =>
  apiJson<{ ok: boolean; speech: string; media?: MediaState }>('/api/media/control', {
    method: 'POST',
    body: JSON.stringify({ action, volume_pct }),
  })

export const intercomSpeak = (text: string) =>
  apiJson<{ ok: boolean; error?: string }>('/api/intercom/speak', {
    method: 'POST',
    body: JSON.stringify({ text }),
  })

export async function intercomAudio(blob: Blob): Promise<{ ok: boolean; error?: string }> {
  const resp = await fetch('/api/intercom/audio', {
    method: 'POST',
    credentials: 'include',
    body: blob,
  })
  return (await resp.json()) as { ok: boolean; error?: string }
}

export const setGuardConfig = (payload: { enabled?: boolean; threshold_db?: number }) =>
  apiJson<{ ok: boolean; enabled: boolean; threshold_db: number; noise_db: number | null }>('/api/guard', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const createRoutine = (text: string) =>
  apiJson<{ ok: boolean; speech?: string; error?: string; routines?: VoiceRoutineItem[] }>('/api/routines', {
    method: 'POST',
    body: JSON.stringify({ text }),
  })

export const createRoutineStructured = (payload: RoutineStructuredPayload) =>
  apiJson<{ ok: boolean; routine?: VoiceRoutineItem; error?: string; routines?: VoiceRoutineItem[] }>('/api/routines', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const updateRoutine = (id: number, payload: RoutineStructuredPayload) =>
  apiJson<{ ok: boolean; routine?: VoiceRoutineItem; error?: string; routines?: VoiceRoutineItem[] }>(`/api/routines/${id}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const toggleRoutine = (id: number) =>
  apiJson<{ ok: boolean; routines?: VoiceRoutineItem[] }>(`/api/routines/${id}/toggle`, { method: 'POST' })

export const runRoutine = (id: number) =>
  apiJson<{ ok: boolean; speech?: string; routines?: VoiceRoutineItem[] }>(`/api/routines/${id}/run`, { method: 'POST', body: '{}' })

export const deleteRoutine = (id: number) =>
  apiJson<{ ok: boolean; routines?: VoiceRoutineItem[] }>(`/api/routines/${id}`, { method: 'DELETE' })

export type HaAutomationEntity = {
  entity_id: string
  domain: string
  name: string
  state: string
  unit?: string
}

export const getHaEntities = () =>
  apiJson<{ ok: boolean; count?: number; entities: HaAutomationEntity[]; error?: string }>('/api/ha/entities')

export const getDisplayBrightness = () =>
  apiJson<{ ok: boolean; value: number }>('/api/display_brightness')

export const setDisplayBrightness = (value: number) =>
  apiJson<{ ok: boolean; value: number }>('/api/display_brightness', {
    method: 'POST',
    body: JSON.stringify({ value }),
  })

export type HaInspectionResult = {
  ok: boolean
  checked_at?: string
  total_entities?: number
  issues_total: number
  spoken_summary: string
  detailed_report?: string
  broken_refs: { source_kind: string; source_title: string; entity_id: string; reason: string }[]
  offline_entities: { entity_id: string; name: string; state: string; domain: string }[]
  ignored_offline: { entity_id: string; name: string; state: string; domain: string }[]
  ignore_patterns?: string[]
  low_battery: { entity_id: string; name: string; level: number | null; state?: string }[]
  trace_errors: { item_id: string; error: string; state: string }[]
}

export type HaClimateResult = {
  ok: boolean
  hours?: number
  speech: string
  sensors?: { entity_id: string; name: string; device_class: string; unit: string; current: number; min: number; max: number; avg: number; trend_6h: number }[]
  suggestion?: { rule_text: string; pitch: string } | null
}

export type AbsenceDigestResult = {
  ok: boolean
  hours?: number
  episode_count?: number
  summary?: string
  speech: string
}

export const getHaInspection = () =>
  apiJson<HaInspectionResult>('/api/ha/inspect', { method: 'GET', cache: 'no-store' })

export const updateHaIgnore = (payload: { pattern?: string; action?: 'add' | 'remove'; patterns?: string[] }) =>
  apiJson<{ ok: boolean; patterns: string[] }>('/api/ha/ignore', { method: 'POST', body: JSON.stringify(payload) })

export const getHaClimate = (hours = 48) =>
  apiJson<HaClimateResult>(`/api/ha/climate?hours=${hours}`, { method: 'GET', cache: 'no-store' })

export const getVisionAbsenceDigest = (hours = 12) =>
  apiJson<AbsenceDigestResult>(`/api/vision/absence_digest?hours=${hours}`, { method: 'GET', cache: 'no-store' })

export type VoiceProfileItem = {
  id: number
  name: string
  role: 'owner' | 'family' | 'guest'
  samples_count: number
  created_at: string
}

export type VoiceEventItem = {
  id: number
  ts: number
  transcript: string
  speaker_name: string
  speaker_role: string
  speaker_score: number | null
  rms_dbfs: number | null
  wake_cutoff: number | null
  route: string
  brain_ms: number
  llm_ms: number
  total_ms: number
}

export type AdaptiveWakeState = {
  enabled: boolean
  playing: boolean
  active_cutoff: number
  base_cutoff: number
  music_cutoff: number
}

export type AnalyticsPayload = {
  ok: boolean
  events: VoiceEventItem[]
  noise_history: { ts: number; db: number }[]
  voice_profiles: VoiceProfileItem[]
  guest_guard: boolean
  speaker_match_threshold: number
  last_sample: {
    ready: boolean
    age_sec: number | null
    duration_sec: number
    matched_speaker: string
    matched_role: string
    matched_score: number | null
    rms_dbfs: number | null
  }
  adaptive_wake: AdaptiveWakeState
}

export const getAnalytics = () =>
  apiJson<AnalyticsPayload>('/api/analytics', { method: 'GET', cache: 'no-store' })

export const enrollVoiceProfile = (name: string, role: 'owner' | 'family' | 'guest') =>
  apiJson<AnalyticsPayload & { error?: string }>('/api/voice-profiles/enroll', {
    method: 'POST',
    body: JSON.stringify({ name, role }),
  })

export const deleteVoiceProfile = (id: number) =>
  apiJson<AnalyticsPayload>(`/api/voice-profiles/${id}`, { method: 'DELETE' })

export const setVoiceConfig = (payload: { guest_guard?: boolean; speaker_match_threshold?: number }) =>
  apiJson<AnalyticsPayload>('/api/voice-profiles/config', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const setAdaptiveWake = (payload: { enabled?: boolean; base_cutoff?: number; music_cutoff?: number }) =>
  apiJson<AnalyticsPayload>('/api/adaptive-wake', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export type VisionEventRecord = {
  id: string
  label: string
  label_ru: string
  face: string
  zones: string[]
  start_time: number
  end_time?: number | null
}

export type VisionStatus = {
  online: boolean
  camera: string
  available_cameras?: string[]
  frigate_url?: string
  go2rtc_url?: string
  go2rtc_online?: boolean
  go2rtc_streams?: string[]
  mqtt_connected: boolean
  camera_fps: number | null
  inference_ms: number | null
  counts: Record<string, number>
  active_faces: string[]
  active_labels: string[]
  recent_events: VisionEventRecord[]
  cloud_vision_enabled: boolean
}

export const getVisionStatus = (camera = '') =>
  apiJson<VisionStatus>(`/api/vision/status${camera ? `?camera=${encodeURIComponent(camera)}` : ''}`, {
    method: 'GET',
    cache: 'no-store',
  })

export type ArtistAliasItem = {
  id: number
  alias_text: string
  canonical_artist: string
  created_at?: string
}

export type BackupItem = {
  filename: string
  size_bytes: number
  mtime: number
}

export type FrigateWatchItem = {
  id: number
  label: string
  camera: string
  message: string
  expires_at: number
  created_at?: string
}

export const addArtistAlias = (alias_text: string, canonical_artist: string) =>
  apiJson<{ ok: boolean; alias?: ArtistAliasItem; aliases?: ArtistAliasItem[]; error?: string }>('/api/ui/artist_aliases', {
    method: 'POST',
    body: JSON.stringify({ alias_text, canonical_artist }),
  })

export const deleteArtistAlias = (id: number) =>
  apiJson<{ ok: boolean; aliases?: ArtistAliasItem[] }>(`/api/ui/artist_aliases/${id}`, {
    method: 'DELETE',
  })

export const createDbBackup = () =>
  apiJson<{ ok: boolean; backup?: BackupItem; backups?: BackupItem[] }>('/api/ui/backups/create', {
    method: 'POST',
  })

export const deleteFrigateWatch = (id: number) =>
  apiJson<{ ok: boolean; watches?: FrigateWatchItem[] }>(`/api/vision/watches/${id}`, {
    method: 'DELETE',
  })

export const inspectVision = (payload: {
  action: 'analyze_frame' | 'local_status' | 'send_telegram' | 'search_events' | 'set_privacy'
  question?: string
  camera?: string
  enabled?: boolean
}) =>
  apiJson<{ ok: boolean; speech?: string; blocked?: boolean; cloud_vision_enabled?: boolean; matches?: string[] }>(
    '/api/vision/inspect',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  )
