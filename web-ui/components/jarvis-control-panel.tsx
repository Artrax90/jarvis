'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AutomationBuilder } from './automation-builder'
import { LiveWidgets } from './live-widgets'
import { PartsInventory } from './parts-inventory'
import {
  Activity,
  AlarmClock,
  BarChart3,
  Brain,
  Camera,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Cpu,
  Database,
  Eye,
  EyeOff,
  Gauge,
  Globe2,
  HardDrive,
  Heart,
  Languages,
  Lightbulb,
  ListTodo,
  LoaderCircle,
  LockKeyhole,
  Menu,
  Mic,
  Mic2,
  Moon,
  Music,
  Network,
  Package,
  Pause,
  Play,
  Plus,
  Radio,
  RefreshCw,
  Search,
  Send,
  Settings2,
  Shield,
  SkipForward,
  Speaker,
  Sparkles,
  Square,
  Sun,
  ThumbsDown,
  Trash2,
  UserCheck,
  Users,
  Volume2,
  Wifi,
  X,
  Zap,
} from 'lucide-react'
import {
  addArtistAlias,
  addMemory,
  addPronunciation,
  checkManagedServer,
  controlMedia,
  createAlarm,
  createDbBackup,
  deleteArtistAlias,
  createRoutine,
  createRoutineStructured,
  createSkill,
  deleteAlarm,
  deleteManagedServer,
  deleteMemory,
  deleteProfile,
  deletePronunciation,
  deleteReminder,
  deleteRoutine,
  deleteScheduledAction,
  deleteSkill,
  deleteVoiceProfile,
  detectTelegramChatId,
  enrollVoiceProfile,
  flushDndBuffer,
  getAnalytics,
  getAuthStatus,
  getDisplayBrightness,
  getFlashInfo,
  getHaClimate,
  getHaEntities,
  getHaInspection,
  getManagedServers,
  getSettings,
  getUiState,
  getVisionAbsenceDigest,
  getVisionStatus,
  inspectVision,
  intercomAudio,
  intercomSpeak,
  loginPin,
  mockUiState,
  runRoutine,
  saveCalendarIcs,
  saveManagedServer,
  testManagedServer,
  saveSettings,
  sendTelegramTest,
  setAdaptiveWake,
  setDisplayBrightness,
  setGuardConfig,
  setModes,
  setVoiceConfig,
  synthesizeTtsPreview,
  testHaConnection,
  testLlmConnection,
  testProxyConnection,
  toggleAlarm,
  toggleRoutine,
  toggleSkill,
  updateHaIgnore,
  updateRoutine,
  upsertProfile,
  type AnalyticsPayload,
  type FlashInfo,
  type HaAutomationEntity,
  type HaClimateResult,
  type HaInspectionResult,
  type HaSyncResult,
  type JarvisSettings,
  type RoutineStepItem,
  type VoiceRoutineItem,
  type JarvisUiState,
  type ManagedServerItem,
  type VisionStatus,
} from '@/lib/jarvis-api'

type Language = 'EN' | 'RU'
type View = 'dashboard' | 'live' | 'automations' | 'inventory' | 'analytics' | 'settings' | 'flasher'

const labels = {
  EN: {
    dashboard: 'Dashboard',
    analytics: 'Live analytics',
    settings: 'Setup & settings',
    flasher: 'Speaker flasher',
    overview: 'SYSTEM OVERVIEW',
    online: 'J.A.R.V.I.S. Brain — Online',
    offline: 'J.A.R.V.I.S. Brain — Preview',
    subtitleCalm: 'Your home is calm. All systems are operating normally.',
    subtitleNight: 'Night mode is active. Quiet responses enabled.',
    subtitleDnd: 'Do Not Disturb is active. Notifications are queued.',
    profile: 'User profile',
    memory: 'Long-term memory',
    pronunciation: 'Pronunciation dictionary',
    schedule: 'Alarms & reminders',
    buffer: 'Night / DND buffer',
    dialogues: 'Recent dialogues',
    skills: 'Custom skills',
    viewAll: 'Show all',
    collapse: 'Collapse',
    add: 'Add',
    search: 'Search memories…',
    remember: 'Remember a new fact…',
    flush: 'Flush all',
    wizard: 'First-run setup wizard',
    continue: 'Continue setup',
    security: 'Security',
    home: 'Home Assistant',
    ai: 'AI & Proxy',
    voice: 'Voice & Alerts',
    flash: 'Flash speaker',
    save: 'Save changes',
    test: 'Test connection',
    back: 'Back to dashboard',
    connected: 'Connected',
    start: 'Start flashing',
    connect: 'Select local COM port',
    board: 'Select your hardware',
    settingsTitle: 'Make J.A.R.V.I.S. yours',
    settingsSub: 'Connect your home, tune the intelligence, and shape how your assistant sounds.',
    flashTitle: 'Bring your speaker online',
    flashSub: 'Provision a voice satellite to your local network.',
    cancel: 'Cancel',
    generate: 'Create skill',
    quickModes: 'QUICK MODES',
    nightMode: 'Night Mode',
    dndMode: 'DND Mode',
    autoNight: 'Auto-Night (23:00–07:00)',
    flushBtn: 'Flush DND buffer',
    testTg: 'Test Telegram',
    refresh: 'Refresh',
  },
  RU: {
    dashboard: 'Панель управления',
    analytics: 'Аналитика и голос',
    settings: 'Настройка',
    flasher: 'Прошивка колонки',
    overview: 'ОБЗОР СИСТЕМЫ',
    online: 'Мозг J.A.R.V.I.S. — в сети',
    offline: 'Мозг J.A.R.V.I.S. — предпросмотр',
    subtitleCalm: 'Дома спокойно. Все системы работают штатно.',
    subtitleNight: 'Активен ночной режим. Колонка отвечает тише.',
    subtitleDnd: 'Активен режим «Не беспокоить». Уведомления отложены.',
    profile: 'Профиль пользователя',
    memory: 'Долговременная память',
    pronunciation: 'Словарь произношения',
    schedule: 'Будильники и напоминания',
    buffer: 'Ночной режим / DND',
    dialogues: 'Недавние диалоги',
    skills: 'Пользовательские навыки',
    viewAll: 'Показать все',
    collapse: 'Свернуть',
    add: 'Добавить',
    search: 'Поиск в памяти…',
    remember: 'Запомнить новый факт…',
    flush: 'Очистить всё',
    wizard: 'Первоначальная настройка',
    continue: 'Продолжить настройку',
    security: 'Безопасность',
    home: 'Home Assistant',
    ai: 'ИИ и прокси',
    voice: 'Голос и уведомления',
    flash: 'Прошивка колонки',
    save: 'Сохранить',
    test: 'Проверить соединение',
    back: 'К панели управления',
    connected: 'Подключено',
    start: 'Начать прошивку',
    connect: 'Выбрать COM-порт',
    board: 'Выберите устройство',
    settingsTitle: 'Настройте J.A.R.V.I.S.',
    settingsSub: 'Подключите умный дом, настройте интеллект и голос ассистента.',
    flashTitle: 'Подключите голосовую колонку',
    flashSub: 'Настройте голосовой спутник в локальной сети.',
    cancel: 'Отмена',
    generate: 'Создать навык',
    quickModes: 'БЫСТРЫЕ РЕЖИМЫ',
    nightMode: 'Ночной режим',
    dndMode: 'Не беспокоить',
    autoNight: 'Авто-ночь (23:00–07:00)',
    flushBtn: 'Сбросить буфер DND',
    testTg: 'Тест в Telegram',
    refresh: 'Обновить',
  },
} as const

function Panel({
  title,
  icon: Icon,
  action,
  children,
  className = '',
}: {
  title: string
  icon: typeof Brain
  action?: React.ReactNode
  children: React.ReactNode
  className?: string
}) {
  return (
    <section className={`panel ${className}`}>
      <div className="panel-head">
        <div className="panel-title">
          <span className="panel-icon">
            <Icon size={16} />
          </span>
          <h2>{title}</h2>
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

function Toggle({ checked, onChange, label }: { checked: boolean; onChange: () => void; label: string }) {
  return (
    <button type="button" aria-label={label} aria-pressed={checked} onClick={onChange} className={`toggle ${checked ? 'is-on' : ''}`}>
      <span />
    </button>
  )
}

function Field({
  label,
  placeholder = '',
  type = 'text',
  value,
  onChange,
  secret = false,
}: {
  label: string
  placeholder?: string
  type?: string
  value: string
  onChange: (val: string) => void
  secret?: boolean
}) {
  const [shown, setShown] = useState(false)
  return (
    <label className="field">
      <span>{label}</span>
      <div className="field-wrap">
        <input
          type={secret && !shown ? 'password' : type}
          placeholder={placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
        {secret && (
          <button type="button" aria-label={shown ? 'Скрыть' : 'Показать'} onClick={() => setShown(!shown)}>
            {shown ? <EyeOff size={15} /> : <Eye size={15} />}
          </button>
        )}
      </div>
    </label>
  )
}

function formatGreeting(lang: Language, name: string): { eyebrow: string; title: string } {
  const now = new Date()
  const hr = now.getHours()
  const locale = lang === 'RU' ? 'ru-RU' : 'en-US'
  const eyebrow = now
    .toLocaleDateString(locale, { weekday: 'long', day: 'numeric', month: 'long' })
    .toUpperCase()
  const cleanName = name.trim() || 'Сергей'
  if (lang === 'EN') {
    const part = hr >= 5 && hr < 12 ? 'Good morning' : hr < 17 ? 'Good afternoon' : hr < 23 ? 'Good evening' : 'Good night'
    return { eyebrow, title: `${part}, ${cleanName}.` }
  }
  const part = hr >= 5 && hr < 12 ? 'Доброе утро' : hr < 17 ? 'Добрый день' : hr < 23 ? 'Добрый вечер' : 'Доброй ночи'
  return { eyebrow, title: `${part}, ${cleanName}.` }
}

function formatTurnTime(ts: number, lang: Language): string {
  if (!ts) return ''
  return new Date(ts * 1000).toLocaleTimeString(lang === 'RU' ? 'ru-RU' : 'en-US', {
    hour: '2-digit',
    minute: '2-digit',
  })
}

export default function JarvisControlPanel() {
  const [lang, setLang] = useState<Language>('RU')
  const [theme, setTheme] = useState<'light' | 'dark'>('light')
  const [dispBri, setDispBri] = useState<number>(100)
  const [dispBriLoaded, setDispBriLoaded] = useState(false)
  const [view, setView] = useState<View>('dashboard')
  const [collapsed, setCollapsed] = useState(false)
  const [mobileNav, setMobileNav] = useState(false)
  const [toast, setToast] = useState('')

  // Auth PIN state
  const [authChecked, setAuthChecked] = useState(false)
  const [authLocked, setAuthLocked] = useState(false)
  const [pinInput, setPinInput] = useState('')
  const [pinError, setPinError] = useState('')

  // Live backend state
  const [state, setState] = useState<JarvisUiState>(mockUiState)
  const [settings, setSettings] = useState<JarvisSettings>({
    user_name: 'Сергей',
    honorific: 'Сэр',
    city: 'Москва',
    timezone: 'Europe/Moscow',
    ha_url: 'http://192.168.1.144',
    llm_provider: 'gemini',
    llm_model: 'gemini-3.5-flash-lite',
    llm_fallback: 'deepseek:deepseek-chat -> ollama:jarvis-qwen3b:latest',
    llm_persona: 'classic',
    proxy_mode: 'external',
    proxy_url: 'http://127.0.0.1:10809',
    route_llm: true,
    route_tg: false,
    route_search: false,
    stt_engine: 'gigaam',
    stt_lang: 'ru',
    tts_engine: 'piper',
    tts_voice: 'baranov',
    tts_speed: 100,
    tts_dsp: 'jarvis_studio',
    speaker_board: 'ESP32-S3-N16R8',
    wake_word: 'Джарвис',
    wake_sensitivity: 86,
    jarvis_host: '192.168.1.141',
  })
  const [haEntities, setHaEntities] = useState<HaSyncResult['entities'] | null>(null)
  const [flashInfo, setFlashInfo] = useState<FlashInfo>({
    firmware_available: false,
    firmware_filename: null,
    firmware_size: 0,
    server_ports: [],
    saved_board: 'ESP32-S3-N16R8',
  })

  // Dashboard interactive forms
  const [query, setQuery] = useState('')
  const [factInput, setFactInput] = useState('')
  const [showAddProfile, setShowAddProfile] = useState(false)
  const [profKey, setProfKey] = useState('')
  const [profVal, setProfVal] = useState('')
  const [showAddPron, setShowAddPron] = useState(false)
  const [pronWord, setPronWord] = useState('')
  const [pronVal, setPronVal] = useState('')
  const [aliasInput, setAliasInput] = useState('')
  const [aliasCanon, setAliasCanon] = useState('')
  const [showAddAlias, setShowAddAlias] = useState(false)
  const [backupBusy, setBackupBusy] = useState(false)
  const [showAddAlarm, setShowAddAlarm] = useState(false)
  const [alarmTime, setAlarmTime] = useState('07:30')
  const [alarmLabel, setAlarmLabel] = useState('Подъём')
  const [calUrl, setCalUrl] = useState('')
  const [showAllTurns, setShowAllTurns] = useState(false)
  const [skillPrompt, setSkillPrompt] = useState('')
  const [skillBusy, setSkillBusy] = useState(false)
  const [intercomText, setIntercomText] = useState('')
  const [intercomBusy, setIntercomBusy] = useState(false)
  const [recordingIntercom, setRecordingIntercom] = useState(false)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const [routineText, setRoutineText] = useState('')
  const [routineBusy, setRoutineBusy] = useState(false)
  const [showBuilder, setShowBuilder] = useState(false)
  const [editRoutineId, setEditRoutineId] = useState<number | null>(null)
  const [rbTitle, setRbTitle] = useState('')
  const [rbType, setRbType] = useState<'phrase' | 'cron' | 'state'>('phrase')
  const [rbPhrases, setRbPhrases] = useState('')
  const [rbTime, setRbTime] = useState('23:00')
  const [rbWeekdays, setRbWeekdays] = useState('')
  const [rbEntity, setRbEntity] = useState('binary_sensor.dzharvis_kolonka_test_prisutstvie_radar')
  const [rbState, setRbState] = useState('off')
  const [rbSteps, setRbSteps] = useState<RoutineStepItem[]>([{ kind: 'ha_service', domain: 'light', service: 'turn_off', data: { entity_id: '' } }])
  const [autoEntities, setAutoEntities] = useState<HaAutomationEntity[]>([])
  const [haEntitiesBusy, setHaEntitiesBusy] = useState(false)
  const [haDomainFilter, setHaDomainFilter] = useState<string>('all')
  const [haSearch, setHaSearch] = useState<string>('')
  const [analytics, setAnalytics] = useState<AnalyticsPayload | null>(null)
  const [enrollName, setEnrollName] = useState('')
  const [enrollRole, setEnrollRole] = useState<'owner' | 'family' | 'guest'>('owner')
  const [enrollBusy, setEnrollBusy] = useState(false)

  // Settings diagnostics
  const [step, setStep] = useState(0)
  const [wizard, setWizard] = useState(true)
  const [haStatusMsg, setHaStatusMsg] = useState('')
  const [haInspectRes, setHaInspectRes] = useState<HaInspectionResult | null>(null)
  const [haInspectBusy, setHaInspectBusy] = useState(false)
  const [haClimateRes, setHaClimateRes] = useState<HaClimateResult | null>(null)
  const [haClimateBusy, setHaClimateBusy] = useState(false)
  const [llmStatusMsg, setLlmStatusMsg] = useState('')
  const [proxyStatusMsg, setProxyStatusMsg] = useState('')
  const [testingLlm, setTestingLlm] = useState(false)
  const [testingProxy, setTestingProxy] = useState(false)
  const [playingTts, setPlayingTts] = useState(false)
  const audioRef = useRef<HTMLAudioElement | null>(null)

  // Managed Remote SSH Servers
  const [servers, setServers] = useState<ManagedServerItem[]>([])
  const [srvName, setSrvName] = useState('')
  const [srvHost, setSrvHost] = useState('')
  const [srvPort, setSrvPort] = useState('22')
  const [srvUser, setSrvUser] = useState('root')
  const [srvSecret, setSrvSecret] = useState('')
  const [checkingSrvId, setCheckingSrvId] = useState<number | null>(null)
  const [srvReport, setSrvReport] = useState('')
  const [visionStatus, setVisionStatus] = useState<VisionStatus | null>(null)
  const [visionSnapTs, setVisionSnapTs] = useState<number>(() => Date.now())
  const [visionQuestion, setVisionQuestion] = useState('')
  const [visionReply, setVisionReply] = useState('')
  const [visionBusy, setVisionBusy] = useState(false)
  const [visionAutoRefresh, setVisionAutoRefresh] = useState(true)
  const [visionStreamMode, setVisionStreamMode] = useState<'live' | 'snapshot'>('live')
  const [volDraft, setVolDraft] = useState<number | null>(null)
  const volHoldUntilRef = useRef<number>(0)
  const volDebounceRef = useRef<number | null>(null)
  const lastCommittedVolRef = useRef<number | null>(null)
  const mediaHoldUntilRef = useRef<number>(0)
  const [mediaBusy, setMediaBusy] = useState(false)
  const [eventsQuery, setEventsQuery] = useState('')

  // Hardware Flasher state (Web Serial + esptool-js)
  const [board, setBoard] = useState('ESP32-S3-N16R8')
  const [serialPort, setSerialPort] = useState<any>(null)
  const [serialPortLabel, setSerialPortLabel] = useState('')
  const [flashProgress, setFlashProgress] = useState(0)
  const [serialLog, setSerialLog] = useState<string[]>([
    '[готово] Консоль прошивки ESP32-S3 инициализирована.',
    '[инфо] Подключите колонку по USB-кабелю и выберите COM-порт.',
  ])

  const t = labels[lang]
  const notify = useCallback((message: string) => {
    setToast(message)
    window.setTimeout(() => setToast(''), 3000)
  }, [])

  const appendLog = useCallback((msg: string) => {
    const now = new Date().toLocaleTimeString('ru-RU', { hour12: false })
    setSerialLog((prev) => [...prev, `[${now}] ${msg}`].slice(-30))
  }, [])

  const applyServerState = useCallback((st: JarvisUiState) => {
    setState((prev) => {
      const nowMs = Date.now()
      const holdMedia = nowMs < mediaHoldUntilRef.current
      const holdVol = nowMs < volHoldUntilRef.current
      if (holdMedia && prev.media) {
        return { ...st, media: prev.media }
      }
      if (holdVol && prev.media?.volume_pct != null && st.media) {
        return { ...st, media: { ...st.media, volume_pct: prev.media.volume_pct } }
      }
      return st
    })
  }, [])

  const loadAll = useCallback(async (quiet = true) => {
    const st = await getUiState()
    applyServerState(st)
    setCalUrl(st.modes?.calendar_ics_url || '')

    const auth = await getAuthStatus()
    setAuthLocked(Boolean(auth.required && !auth.authenticated))
    setAuthChecked(true)

    if (!auth.required || auth.authenticated) {
      try {
        const sRes = await getSettings()
        if (sRes.ok && sRes.settings) {
          setSettings((prev) => ({ ...prev, ...sRes.settings }))
          if (typeof sRes.settings.wizard_dismissed === 'boolean') {
            setWizard(!sRes.settings.wizard_dismissed)
          }
          if (typeof sRes.settings.speaker_board === 'string' && sRes.settings.speaker_board) {
            setBoard(sRes.settings.speaker_board)
          }
        }
      } catch {
        // Ignore if preview mock
      }
    }

    const fi = await getFlashInfo()
    setFlashInfo(fi)
    const sr = await getManagedServers()
    if (sr.ok) setServers(sr.servers || [])
    if (!quiet) {
      notify(lang === 'RU' ? 'Состояние системы обновлено' : 'System state refreshed')
    }
  }, [lang, notify])

  useEffect(() => {
    void loadAll(true)
    const id = window.setInterval(() => {
      void getUiState().then(applyServerState).catch(() => {})
    }, 5000)
    return () => window.clearInterval(id)
  }, [loadAll, applyServerState])

  const loadAnalytics = useCallback(async () => {
    try {
      const data = await getAnalytics()
      if (data.ok) setAnalytics(data)
    } catch {
      // Ignore if auth locked or offline
    }
  }, [])

  useEffect(() => {
    if (view !== 'analytics') return
    void loadAnalytics()
    const id = window.setInterval(() => {
      void loadAnalytics()
    }, 4000)
    return () => window.clearInterval(id)
  }, [view, loadAnalytics])

  const loadVisionStatus = useCallback(async () => {
    try {
      const cam = String(settings.frigate_camera || '').trim()
      const data = await getVisionStatus(cam)
      setVisionStatus(data)
    } catch {
      // Ignore if Frigate is unreachable
    }
  }, [settings.frigate_camera])

  useEffect(() => {
    if (view !== 'settings' || step !== 6) return
    void loadVisionStatus()
    if (visionStreamMode === 'snapshot') setVisionSnapTs(Date.now())
    if (!visionAutoRefresh) return
    const id = window.setInterval(() => {
      if (visionStreamMode === 'snapshot') setVisionSnapTs(Date.now())
      void loadVisionStatus()
    }, visionStreamMode === 'live' ? 4000 : 3000)
    return () => window.clearInterval(id)
  }, [view, step, visionAutoRefresh, visionStreamMode, loadVisionStatus])

  const handlePinUnlock = async () => {
    setPinError('')
    try {
      const res = await loginPin(pinInput)
      if (res.ok) {
        setAuthLocked(false)
        setPinInput('')
        await loadAll(true)
      }
    } catch (e) {
      setPinError(e instanceof Error ? e.message : 'Неверный PIN')
    }
  }

  const updateSetting = (key: string, val: string | number | boolean) => {
    setSettings((prev) => ({ ...prev, [key]: val }))
  }

  const filteredMemories = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return state.memories
    return state.memories.filter((m) => m.fact.toLowerCase().includes(q))
  }, [state.memories, query])

  const night = Boolean(state.modes?.night_mode)
  const dnd = Boolean(state.modes?.dnd_mode)
  const autoNight = Boolean(state.modes?.night_auto)
  const allAlarms = state.all_alarms ?? state.alarms ?? []
  const pronEntries = Object.entries(state.pronunciations || {})
  const turns = showAllTurns ? [...state.recent_turns].reverse() : [...state.recent_turns].slice(-4).reverse()
  const userName = String(settings.user_name || state.profile.find((p) => p.key_name === 'preferred_name')?.value_text || 'Artrax')
  const { eyebrow, title } = formatGreeting(lang, userName)
  const subtitle = night ? t.subtitleNight : dnd ? t.subtitleDnd : t.subtitleCalm

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem('jarvis_theme')
      if (saved === 'dark' || saved === 'light') {
        setTheme(saved)
        document.documentElement.setAttribute('data-theme', saved)
      }
    } catch {
      // ignore
    }
  }, [])

  const toggleTheme = () => {
    const next = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    document.documentElement.setAttribute('data-theme', next)
    try {
      window.localStorage.setItem('jarvis_theme', next)
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    if (dispBriLoaded) return
    void getDisplayBrightness()
      .then((res) => {
        if (res.ok && typeof res.value === 'number') setDispBri(res.value)
        setDispBriLoaded(true)
      })
      .catch(() => setDispBriLoaded(true))
  }, [dispBriLoaded])

  const handleDisplayBrightnessChange = (val: number) => {
    setDispBri(val)
    void setDisplayBrightness(val).then((res) => {
      if (!res.ok) notify(lang === 'RU' ? 'Не удалось изменить яркость дисплея' : 'Failed to set display brightness')
    })
  }

  const handleModeToggle = async (patch: { night_mode?: boolean; night_auto?: boolean; dnd_mode?: boolean }) => {
    try {
      const res = await setModes(patch)
      setState((prev) => ({
        ...prev,
        modes: {
          ...prev.modes,
          night_mode: res.night_mode,
          night_auto: res.night_auto,
          dnd_mode: res.dnd_mode,
        },
        health: {
          ...prev.health,
          night_mode: res.night_mode,
          dnd_mode: res.dnd_mode,
        },
      }))
      notify(lang === 'RU' ? 'Режим обновлён' : 'Mode updated')
    } catch {
      notify(lang === 'RU' ? 'Ошибка переключения режима' : 'Failed to toggle mode')
    }
  }

  const handleFlushDnd = async () => {
    const res = await flushDndBuffer()
    notify(
      res.count > 0
        ? lang === 'RU'
          ? `Доставлено отложенных уведомлений: ${res.count}`
          : `Delivered ${res.count} queued notifications`
        : lang === 'RU'
          ? 'Буфер DND пуст'
          : 'DND buffer is already empty',
    )
    await loadAll(true)
  }

  const handleTestTelegram = async () => {
    const res = await sendTelegramTest('🔔 Тестовое уведомление из веб-панели Джарвиса.')
    notify(
      res.sent
        ? lang === 'RU'
          ? 'Тестовое сообщение отправлено в Telegram'
          : 'Telegram test message sent'
        : `${lang === 'RU' ? 'Ошибка Telegram' : 'Telegram error'}: ${res.reason}`,
    )
  }

  const guardEnabled = Boolean(state.guard?.enabled)
  const guardNoise = state.guard?.noise_db ?? null
  const media = state.media
  const routines = state.routines ?? []

  const handleToggleGuard = async () => {
    try {
      const res = await setGuardConfig({ enabled: !guardEnabled })
      setState((prev) => ({
        ...prev,
        guard: { enabled: res.enabled, threshold_db: res.threshold_db, noise_db: res.noise_db },
      }))
      notify(
        res.enabled
          ? lang === 'RU'
            ? 'Акустическая охрана включена'
            : 'Acoustic guard enabled'
          : lang === 'RU'
            ? 'Акустическая охрана выключена'
            : 'Acoustic guard disabled',
      )
    } catch {
      notify(lang === 'RU' ? 'Ошибка переключения охраны' : 'Failed to toggle guard')
    }
  }

  const commitVolume = useCallback((pct: number) => {
    if (volDebounceRef.current !== null) {
      window.clearTimeout(volDebounceRef.current)
      volDebounceRef.current = null
    }
    const clamped = Math.max(0, Math.min(100, Math.round(pct)))
    const holdUntil = Date.now() + 5000
    if (lastCommittedVolRef.current === clamped && Date.now() < volHoldUntilRef.current - 500) {
      return
    }
    lastCommittedVolRef.current = clamped
    volHoldUntilRef.current = holdUntil
    setVolDraft(clamped)
    void controlMedia('volume', clamped)
      .then((res) => {
        if (res.media) {
          setState((prev) => ({
            ...prev,
            media: { ...res.media!, volume_pct: clamped },
          }))
        }
      })
      .catch(() => {
        notify(lang === 'RU' ? 'Ошибка изменения громкости' : 'Volume control failed')
      })
      .finally(() => {
        window.setTimeout(() => {
          if (volHoldUntilRef.current === holdUntil) {
            setVolDraft(null)
          }
        }, 5050)
      })
  }, [lang, notify])

  const handleMediaAction = async (action: string, volume_pct?: number) => {
    if (action === 'volume' && volume_pct !== undefined) {
      commitVolume(volume_pct)
      return
    }
    if (mediaBusy) return
    setMediaBusy(true)
    mediaHoldUntilRef.current = Date.now() + 4500
    if (action === 'play_pause') {
      setState((prev) =>
        prev.media
          ? { ...prev, media: { ...prev.media, state: prev.media.state === 'playing' ? 'paused' : 'playing' } }
          : prev,
      )
    } else if (action === 'stop') {
      setState((prev) =>
        prev.media ? { ...prev, media: { ...prev.media, state: 'idle', title: '', artist: '' } } : prev,
      )
    }
    try {
      const res = await controlMedia(action, volume_pct)
      if (res.media) {
        setState((prev) => ({ ...prev, media: res.media }))
      }
      if (res.speech) notify(res.speech)
      if (action === 'like' || action === 'dislike' || action === 'play_favorites' || action === 'play_liked' || action === 'stop' || action === 'next') {
        await loadAll(true)
      }
    } catch {
      notify(lang === 'RU' ? 'Ошибка управления плеером' : 'Media control failed')
    } finally {
      setMediaBusy(false)
    }
  }

  const handleIntercomSpeak = async () => {
    const txt = intercomText.trim()
    if (!txt || intercomBusy) return
    setIntercomBusy(true)
    try {
      const res = await intercomSpeak(txt)
      if (res.ok) {
        setIntercomText('')
        notify(lang === 'RU' ? 'Объявление отправлено на колонку' : 'Announcement sent to speaker')
      } else {
        notify(res.error || (lang === 'RU' ? 'Ошибка интеркома' : 'Intercom failed'))
      }
    } catch {
      notify(lang === 'RU' ? 'Ошибка интеркома' : 'Intercom failed')
    } finally {
      setIntercomBusy(false)
    }
  }

  const handleToggleIntercomRecord = async () => {
    if (recordingIntercom) {
      mediaRecorderRef.current?.stop()
      setRecordingIntercom(false)
      return
    }
    if (!navigator?.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      notify(lang === 'RU' ? 'Микрофон недоступен (требуется HTTPS или localhost)' : 'Microphone unavailable')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const chunks: BlobPart[] = []
      const recorder = new MediaRecorder(stream)
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunks.push(e.data)
      }
      recorder.onstop = async () => {
        stream.getTracks().forEach((tr) => tr.stop())
        const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' })
        if (blob.size < 200) return
        setIntercomBusy(true)
        try {
          const res = await intercomAudio(blob)
          notify(
            res.ok
              ? lang === 'RU'
                ? 'Голосовое объявление воспроизводится на колонке'
                : 'Voice broadcast playing on speaker'
              : res.error || 'Intercom audio error',
          )
        } catch {
          notify(lang === 'RU' ? 'Ошибка отправки голоса' : 'Voice broadcast failed')
        } finally {
          setIntercomBusy(false)
        }
      }
      mediaRecorderRef.current = recorder
      recorder.start()
      setRecordingIntercom(true)
    } catch {
      notify(lang === 'RU' ? 'Нет доступа к микрофону браузера' : 'Microphone permission denied')
    }
  }

  const loadHaEntities = useCallback(async () => {
    setHaEntitiesBusy(true)
    try {
      const res = await getHaEntities()
      if (res.ok && Array.isArray(res.entities)) {
        setAutoEntities(res.entities)
      }
    } catch {
      // ignore
    } finally {
      setHaEntitiesBusy(false)
    }
  }, [])

  useEffect(() => {
    if (view === 'automations' && autoEntities.length === 0 && !haEntitiesBusy) {
      void loadHaEntities()
    }
  }, [view, autoEntities.length, haEntitiesBusy, loadHaEntities])

  const filteredHaEntities = useMemo(() => {
    const q = haSearch.trim().toLowerCase()
    return autoEntities.filter((e) => {
      if (haDomainFilter !== 'all' && e.domain !== haDomainFilter) return false
      if (q && !e.name.toLowerCase().includes(q) && !e.entity_id.toLowerCase().includes(q)) return false
      return true
    })
  }, [autoEntities, haDomainFilter, haSearch])

  const resetBuilder = () => {
    setEditRoutineId(null)
    setRbTitle('')
    setRbType('phrase')
    setRbPhrases('')
    setRbTime('23:00')
    setRbWeekdays('')
    setRbEntity('binary_sensor.dzharvis_kolonka_test_prisutstvie_radar')
    setRbState('off')
    setRbSteps([{ kind: 'command', text: '', label: '' }])
  }

  const openEditBuilder = (rt: VoiceRoutineItem) => {
    setEditRoutineId(rt.id)
    setRbTitle(rt.title || '')
    const tt = (rt.trigger_type === 'cron' || rt.trigger_type === 'state' ? rt.trigger_type : 'phrase') as 'phrase' | 'cron' | 'state'
    setRbType(tt)
    const trig = (rt.trigger || {}) as Record<string, unknown>
    if (tt === 'phrase') {
      const phs = Array.isArray(trig.phrases) ? trig.phrases.map(String) : []
      setRbPhrases(phs.join(', '))
    } else if (tt === 'cron') {
      setRbTime(String(trig.hhmm || '23:00'))
      setRbWeekdays(String(trig.weekdays || ''))
    } else {
      setRbEntity(String(trig.entity_id || 'binary_sensor.dzharvis_kolonka_test_prisutstvie_radar'))
      setRbState(String(trig.to_state || 'off'))
    }
    const st = Array.isArray(rt.steps) && rt.steps.length > 0 ? rt.steps : [{ kind: 'command', text: rt.action_text || '', label: rt.action_text || '' }]
    setRbSteps(st.map((s) => ({ ...s })))
    setShowBuilder(true)
  }

  const applyRoutineTemplate = (tpl: 'sleep' | 'away' | 'work' | 'guests') => {
    setEditRoutineId(null)
    setShowBuilder(true)
    if (tpl === 'sleep') {
      setRbTitle('Пора спать')
      setRbType('phrase')
      setRbPhrases('пора спать, ночной протокол')
      setRbSteps([
        { kind: 'command', text: 'выключи весь свет', label: 'выключить весь свет' },
        { kind: 'command', text: 'включи ночник на 20 минут', label: 'ночник на 20 мин' },
        { kind: 'command', text: 'погода на завтра', label: 'погода на завтра' },
        { kind: 'speak', text: 'Ночной протокол активирован. Спокойной ночи, сэр.', label: 'пожелать спокойной ночи' },
      ])
    } else if (tpl === 'away') {
      setRbTitle('Я ушёл из дома')
      setRbType('state')
      setRbEntity('binary_sensor.dzharvis_kolonka_test_prisutstvie_radar')
      setRbState('off')
      setRbSteps([
        { kind: 'command', text: 'выключи весь свет', label: 'выключить свет' },
        { kind: 'command', text: 'включи охрану', label: 'включить охрану' },
        { kind: 'telegram', text: '🏠 Никого нет дома: свет выключен, охрана включена.', label: 'уведомить в TG' },
      ])
    } else if (tpl === 'work') {
      setRbTitle('Режим работы')
      setRbType('phrase')
      setRbPhrases('режим работы, протокол фокус')
      setRbSteps([
        { kind: 'command', text: 'протокол тишины', label: 'тишина и фокус' },
        { kind: 'speak', text: 'Режим фокуса включён. Не беспокою без срочности.', label: 'подтвердить' },
      ])
    } else {
      setRbTitle('К нам гости')
      setRbType('phrase')
      setRbPhrases('к нам гости, режим гостей')
      setRbSteps([
        { kind: 'command', text: 'к нам гости', label: 'режим гостей' },
        { kind: 'telegram', text: '🎉 Активирован режим гостей на 3 часа.', label: 'уведомить в TG' },
      ])
    }
  }

  const handleSaveBuilder = async () => {
    const title = rbTitle.trim()
    if (!title || routineBusy) {
      notify(lang === 'RU' ? 'Введите название сценария' : 'Enter routine title')
      return
    }
    const cleanSteps = rbSteps
      .map((s) => {
        if (s.kind === 'delay') {
          const sec = Math.max(1, Math.min(60, Number(s.seconds || 5)))
          return { kind: 'delay', seconds: sec, label: `пауза ${sec} сек` }
        }
        if (s.kind === 'ha_service') {
          const dom = (s.domain || 'light').trim()
          const svc = (s.service || 'turn_off').trim()
          const curData = (s.data as Record<string, unknown> | undefined) || {}
          const eid = String(curData.entity_id || '').trim()
          if (!eid) return null
          const outData: Record<string, unknown> = { entity_id: eid }
          if (curData.brightness_pct !== undefined && curData.brightness_pct !== '' && Number(curData.brightness_pct) > 0) {
            outData.brightness_pct = Math.max(1, Math.min(100, Number(curData.brightness_pct)))
          }
          const entMeta = autoEntities.find((x) => x.entity_id === eid)
          const svcLbl = svc === 'turn_on' ? 'Вкл' : svc === 'turn_off' ? 'Выкл' : svc === 'toggle' ? 'Перекл' : svc
          const niceLbl = entMeta ? `${svcLbl}: ${entMeta.name}` : `${dom}.${svc} ${eid}`
          return { kind: 'ha_service', domain: dom, service: svc, data: outData, label: niceLbl.slice(0, 60) }
        }
        const txt = (s.text || '').trim()
        if (!txt) return null
        return { kind: s.kind, text: txt, label: (s.label || txt).slice(0, 60) }
      })
      .filter((x): x is NonNullable<typeof x> => Boolean(x))
    if (cleanSteps.length === 0) {
      notify(lang === 'RU' ? 'Добавьте хотя бы один шаг' : 'Add at least one step')
      return
    }
    let triggerObj: Record<string, unknown> = {}
    if (rbType === 'phrase') {
      const phrases = rbPhrases
        .split(',')
        .map((p) => p.trim().toLowerCase())
        .filter(Boolean)
      if (!phrases.length) phrases.push(title.toLowerCase())
      triggerObj = { phrases }
    } else if (rbType === 'cron') {
      triggerObj = { hhmm: rbTime.trim() || '23:00', weekdays: rbWeekdays.trim() }
    } else {
      triggerObj = { entity_id: rbEntity.trim(), to_state: rbState.trim() || 'off' }
    }
    setRoutineBusy(true)
    try {
      const payload = {
        title,
        trigger_type: rbType,
        trigger_json: JSON.stringify(triggerObj),
        steps: cleanSteps,
      }
      const res = editRoutineId ? await updateRoutine(editRoutineId, payload) : await createRoutineStructured(payload)
      if (res.ok) {
        if (res.routines) setState((prev) => ({ ...prev, routines: res.routines }))
        else await loadAll(true)
        notify(editRoutineId ? 'Сценарий обновлён' : 'Сценарий создан')
        resetBuilder()
        setShowBuilder(false)
      } else {
        notify(res.error || 'Не удалось сохранить сценарий')
      }
    } catch {
      notify('Ошибка сохранения сценария')
    } finally {
      setRoutineBusy(false)
    }
  }

  const handleCreateRoutine = async () => {
    const txt = routineText.trim()
    if (!txt || routineBusy) return
    setRoutineBusy(true)
    try {
      const res = await createRoutine(txt)
      if (res.ok) {
        setRoutineText('')
        if (res.routines) {
          setState((prev) => ({ ...prev, routines: res.routines }))
        } else {
          await loadAll(true)
        }
        notify(res.speech || (lang === 'RU' ? 'Рутина добавлена' : 'Routine created'))
      } else {
        notify(res.error || (lang === 'RU' ? 'Не удалось разобрать правило' : 'Could not parse routine'))
      }
    } catch {
      notify(lang === 'RU' ? 'Ошибка создания рутины' : 'Failed to create routine')
    } finally {
      setRoutineBusy(false)
    }
  }

  const handleAddProfile = async () => {
    if (!profKey.trim() || !profVal.trim()) return
    await upsertProfile(profKey.trim(), profVal.trim())
    setProfKey('')
    setProfVal('')
    setShowAddProfile(false)
    notify(lang === 'RU' ? 'Профиль обновлён' : 'Profile updated')
    await loadAll(true)
  }

  const handleAddFact = async () => {
    if (!factInput.trim()) return
    await addMemory(factInput.trim())
    setFactInput('')
    notify(lang === 'RU' ? 'Факт сохранён в памяти' : 'Fact saved to memory')
    await loadAll(true)
  }

  const handleAddPron = async () => {
    if (!pronWord.trim() || !pronVal.trim()) return
    const res = await addPronunciation(pronWord.trim(), pronVal.trim())
    if (res.ok === false) {
      notify(res.error || 'Ошибка словаря произношения')
      return
    }
    setPronWord('')
    setPronVal('')
    setShowAddPron(false)
    notify(lang === 'RU' ? 'Произношение добавлено' : 'Pronunciation saved')
    await loadAll(true)
  }

  const handleAddAlias = async () => {
    if (!aliasInput.trim() || !aliasCanon.trim()) return
    const res = await addArtistAlias(aliasInput.trim(), aliasCanon.trim())
    if (!res.ok) {
      notify(res.error || 'Ошибка добавления алиаса')
      return
    }
    setAliasInput('')
    setAliasCanon('')
    setShowAddAlias(false)
    notify(lang === 'RU' ? 'Алиас исполнителя сохранён' : 'Artist alias saved')
    await loadAll(true)
  }

  const handleCreateBackup = async () => {
    setBackupBusy(true)
    try {
      const res = await createDbBackup()
      if (res.ok && res.backup) {
        notify(lang === 'RU' ? `Бэкап создан: ${res.backup.filename}` : `Backup created: ${res.backup.filename}`)
        await loadAll(true)
      } else {
        notify(lang === 'RU' ? 'Не удалось создать бэкап' : 'Backup failed')
      }
    } finally {
      setBackupBusy(false)
    }
  }

  const handleCreateAlarm = async () => {
    const res = await createAlarm(alarmTime, alarmLabel)
    if (!res.ok) {
      notify(res.error || 'Ошибка создания будильника')
      return
    }
    setShowAddAlarm(false)
    notify(lang === 'RU' ? `Будильник на ${alarmTime} добавлен` : `Alarm set for ${alarmTime}`)
    await loadAll(true)
  }

  const handleSaveCalendar = async () => {
    await saveCalendarIcs(calUrl.trim())
    notify(lang === 'RU' ? 'Ссылка календаря сохранена' : 'Calendar URL saved')
    await loadAll(true)
  }

  const handleCreateSkill = async () => {
    if (!skillPrompt.trim() || skillBusy) return
    setSkillBusy(true)
    try {
      const res = await createSkill(skillPrompt.trim())
      notify(res.message || (res.ok ? 'Навык создан' : 'Не удалось создать навык'))
      if (res.ok) {
        setSkillPrompt('')
        await loadAll(true)
      }
    } finally {
      setSkillBusy(false)
    }
  }

  const handleSaveSettings = async () => {
    try {
      const res = await saveSettings({ ...settings, speaker_board: board, wizard_dismissed: !wizard })
      if (res.settings) setSettings(res.settings)
      notify(lang === 'RU' ? 'Настройки сохранены в базе данных' : 'Settings saved successfully')
    } catch (e) {
      notify(e instanceof Error ? e.message : 'Ошибка сохранения')
    }
  }

  const handleTestHa = async () => {
    setHaStatusMsg(lang === 'RU' ? 'Проверка...' : 'Testing...')
    const res = await testHaConnection(String(settings.ha_url || ''), String(settings.ha_token || ''))
    if (res.ok) {
      setHaEntities(res.entities || null)
      const msg =
        lang === 'RU'
          ? `Подключено · ${res.states_count} сущностей (${res.latency_ms} мс)`
          : `Connected · ${res.states_count} entities (${res.latency_ms} ms)`
      setHaStatusMsg(msg)
      notify(msg)
    } else {
      setHaStatusMsg(res.error || 'Error')
      notify(res.error || 'HA connection failed')
    }
  }

  const handleTestLlm = async () => {
    setTestingLlm(true)
    try {
      const res = await testLlmConnection(settings as Record<string, unknown>)
      if (res.ok) {
        const msg = `${res.latency_ms} мс · «${res.reply}»`
        setLlmStatusMsg(msg)
        notify(msg)
      } else {
        setLlmStatusMsg(res.error || 'Ошибка')
        notify(res.error || 'LLM test failed')
      }
    } finally {
      setTestingLlm(false)
    }
  }

  const handleTestProxy = async () => {
    setTestingProxy(true)
    try {
      const res = await testProxyConnection(settings as Record<string, unknown>)
      if (res.ok) {
        const msg = `IP: ${res.exit_ip} (${res.latency_ms} мс)`
        setProxyStatusMsg(msg)
        notify(msg)
      } else {
        setProxyStatusMsg(res.error || 'Ошибка прокси')
        notify(res.error || 'Proxy test failed')
      }
    } finally {
      setTestingProxy(false)
    }
  }

  const handlePlayTtsPreview = async () => {
    if (playingTts) return
    setPlayingTts(true)
    try {
      const phrase =
        lang === 'RU'
          ? `К вашим услугам, ${settings.honorific || 'сэр'}. Голосовой модуль работает в штатном режиме.`
          : 'At your service, sir. Voice engine is operating normally.'
      const blob = await synthesizeTtsPreview(phrase, String(settings.tts_voice || 'jarvis'))
      const url = URL.createObjectURL(blob)
      const audio = new Audio(url)
      audioRef.current = audio
      audio.onended = () => {
        setPlayingTts(false)
        URL.revokeObjectURL(url)
      }
      audio.onerror = () => {
        setPlayingTts(false)
        URL.revokeObjectURL(url)
      }
      await audio.play()
    } catch (e) {
      setPlayingTts(false)
      notify(e instanceof Error ? e.message : 'Ошибка TTS теста')
    }
  }

  const handleDetectTelegram = async () => {
    const res = await detectTelegramChatId(String(settings.tg_bot_token || ''))
    if (res.ok && res.chat_id) {
      updateSetting('tg_chat_id', res.chat_id)
      notify(
        lang === 'RU'
          ? `Найден Chat ID: ${res.chat_id}${res.bot_username ? ` (@${res.bot_username})` : ''}`
          : `Detected Chat ID: ${res.chat_id}`,
      )
    } else {
      notify(res.error || 'Не удалось определить Chat ID')
    }
  }

  const handlePickWebSerialPort = async () => {
    const nav = navigator as unknown as { serial?: { requestPort: () => Promise<any> } }
    if (!nav.serial) {
      const isHttpIp = window.location.protocol === 'http:' && window.location.hostname !== 'localhost' && window.location.hostname !== '127.0.0.1'
      const hint = isHttpIp
        ? 'Chrome разрешает Web Serial только на HTTPS или localhost. Откройте через SSH-туннель на localhost:8787 или добавьте адрес в chrome://flags/#unsafely-treat-insecure-origin-as-secure.'
        : 'Web Serial поддерживается в Chrome / Edge на компьютере.'
      appendLog(hint)
      notify(hint)
      return
    }
    try {
      const port = await nav.serial.requestPort()
      setSerialPort(port)
      const info = port.getInfo?.() || {}
      const label = info.usbVendorId
        ? `USB ${info.usbVendorId.toString(16).toUpperCase()}:${(info.usbProductId || 0).toString(16).toUpperCase()}`
        : 'Web Serial COM'
      setSerialPortLabel(label)
      appendLog(`Выбран локальный порт: ${label}`)
      notify(`${t.connected}: ${label}`)
    } catch {
      appendLog('Выбор COM-порта отменён пользователем.')
    }
  }

  const runFlash = async () => {
    if (flashProgress > 0 && flashProgress < 100) return
    if (!flashInfo.firmware_available) {
      notify(lang === 'RU' ? 'На сервере нет файла прошивки .factory.bin' : 'Firmware binary not found on server')
      return
    }
    if (!serialPort) {
      await handlePickWebSerialPort()
      return
    }

    setFlashProgress(4)
    setSerialLog([])
    appendLog(`Загружаем прошивку (${(flashInfo.firmware_size / 1024 / 1024).toFixed(2)} MB)...`)
    let transport: any = null
    try {
      const binResp = await fetch('/api/flash/firmware.factory.bin')
      if (!binResp.ok) throw new Error(`HTTP ${binResp.status}`)
      const fwBytes = new Uint8Array(await binResp.arrayBuffer())
      appendLog('Образ загружен. Подключаемся к ESP32 через Web Serial...')
      setFlashProgress(12)

      const { ESPLoader, Transport } = await import('esptool-js')
      transport = new Transport(serialPort, true)
      const loader = new ESPLoader({
        transport,
        baudrate: 460800,
        romBaudrate: 115200,
        terminal: {
          clean: () => setSerialLog([]),
          writeLine: (data: string) => {
            if (data.trim()) appendLog(data.trim())
          },
          write: (data: string) => {
            if (data.trim()) appendLog(data.trim())
          },
        },
      })
      const chip = await loader.main()
      appendLog(`Чип обнаружен: ${chip}`)
      setFlashProgress(26)

      await loader.writeFlash({
        fileArray: [{ data: fwBytes, address: 0x0 }],
        flashSize: 'keep',
        flashMode: 'keep',
        flashFreq: 'keep',
        eraseAll: false,
        compress: true,
        reportProgress: (_idx: number, written: number, total: number) => {
          const pct = 26 + Math.round((written / Math.max(1, total)) * 70)
          setFlashProgress(Math.min(96, pct))
        },
      })
      appendLog('Перезагрузка устройства...')
      await loader.after('hard_reset')
      setFlashProgress(100)
      appendLog('Прошивка успешно завершена!')
      notify(lang === 'RU' ? 'Колонка успешно прошита!' : 'Speaker flashed successfully!')
    } catch (e) {
      const errMsg = e instanceof Error ? e.message : String(e)
      appendLog(`Ошибка прошивки: ${errMsg}`)
      setFlashProgress(0)
      notify(`Ошибка прошивки: ${errMsg}`)
    } finally {
      if (transport) {
        try {
          await transport.disconnect()
        } catch {
          // ignore
        }
      }
    }
  }

  const serviceEntries = Object.entries(state.services || {})
  const onlineCount = serviceEntries.filter(([, ok]) => ok).length

  if (authChecked && authLocked) {
    return (
      <div className="app-shell" style={{ display: 'grid', placeItems: 'center', padding: 24 }}>
        <section className="panel" style={{ width: '100%', maxWidth: 380, textAlign: 'center' }}>
          <div className="brand" style={{ justifyContent: 'center', marginBottom: 16 }}>
            <div className="brand-mark">
              <span>J</span>
              <i />
            </div>
            <div style={{ textAlign: 'left' }}>
              <strong>J.A.R.V.I.S.</strong>
              <small>HOME INTELLIGENCE</small>
            </div>
          </div>
          <h2 style={{ fontSize: 18, margin: '0 0 6px' }}>{lang === 'RU' ? 'Панель защищена PIN-кодом' : 'Dashboard Locked'}</h2>
          <p style={{ margin: '0 0 18px', fontSize: 13.5, color: '#6e6e73' }}>
            {lang === 'RU' ? 'Введите локальный PIN-код администратора' : 'Enter your local administrator PIN'}
          </p>
          <div className="field-wrap" style={{ marginBottom: 12 }}>
            <input
              type="password"
              value={pinInput}
              placeholder="PIN"
              onChange={(e) => setPinInput(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void handlePinUnlock()}
              style={{ textAlign: 'center', letterSpacing: 4 }}
            />
          </div>
          {pinError && <p style={{ color: '#ff3b30', fontSize: 13.5, margin: '0 0 10px' }}>{pinError}</p>}
          <button className="flash-primary" onClick={() => void handlePinUnlock()}>
            <LockKeyhole size={14} /> {lang === 'RU' ? 'Разблокировать' : 'Unlock'}
          </button>
        </section>
      </div>
    )
  }

  const navItems: [View, typeof Activity, string][] = [
    ['dashboard', Activity, t.dashboard],
    ['live', Sparkles, lang === 'RU' ? 'Live-виджеты' : 'Live HUD'],
    ['automations', Zap, lang === 'RU' ? 'Автоматизации' : 'Automations'],
    ['inventory', Package, lang === 'RU' ? 'Склад деталей' : 'Inventory'],
    ['analytics', BarChart3, t.analytics],
    ['settings', Settings2, t.settings],
    ['flasher', Radio, t.flasher],
  ]

  const homeTemp = state.home?.temperature
  const homeCity = state.home?.city || String(settings.city || 'Москва')
  const homeDevices = state.home?.active_devices ?? 0

  return (
    <div className="app-shell">
      <aside className={`sidebar ${collapsed ? 'sidebar-collapsed' : ''} ${mobileNav ? 'mobile-open' : ''}`}>
        <div className="brand">
          <div className="brand-mark">
            <span>J</span>
            <i />
          </div>
          {!collapsed && (
            <div>
              <strong>J.A.R.V.I.S.</strong>
              <small>HOME INTELLIGENCE</small>
            </div>
          )}
          <button className="mobile-close" onClick={() => setMobileNav(false)} aria-label="Закрыть меню">
            <X size={16} />
          </button>
        </div>

        {!collapsed && <div className="nav-label">{t.overview}</div>}
        <nav className="main-nav">
          {navItems.map(([key, Icon, label]) => (
            <button
              key={key}
              onClick={() => {
                setView(key)
                setMobileNav(false)
              }}
              className={`nav-item ${view === key ? 'active' : ''}`}
              title={collapsed ? label : undefined}
            >
              <Icon size={17} />
              {!collapsed && <span>{label}</span>}
              {key === 'dashboard' && !collapsed && <span className="nav-count">⌘ 1</span>}
            </button>
          ))}
        </nav>

        {!collapsed && (
          <>
            <div className="sidebar-divider" />
            <div className="home-card">
              <div className="home-card-top">
                <span className="home-dot" />
                <span>{lang === 'EN' ? 'HOME STATUS' : 'СОСТОЯНИЕ ДОМА'}</span>
                <Wifi size={14} />
              </div>
              <div className="home-card-title">
                {night ? (
                  lang === 'EN' ? (
                    <>Night mode<br />is quiet.</>
                  ) : (
                    <>Тихий ночной<br />режим.</>
                  )
                ) : dnd ? (
                  lang === 'EN' ? (
                    <>Do Not<br />Disturb.</>
                  ) : (
                    <>Режим<br />не беспокоить.</>
                  )
                ) : lang === 'EN' ? (
                  <>Everything feels<br />just right.</>
                ) : (
                  <>Дома всё<br />спокойно.</>
                )}
              </div>
              <div className="home-card-meta">
                <span>
                  <Sun size={13} /> {homeTemp !== null && homeTemp !== undefined ? `${Math.round(homeTemp)}° ${homeCity}` : homeCity}
                </span>
                <span>·</span>
                <span>
                  {lang === 'EN' ? `${homeDevices} active` : `активно: ${homeDevices}`}
                </span>
              </div>
              <div className="home-card-wave">
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
                <i />
              </div>
            </div>
            <div className="sidebar-spacer" />
            <button
              className="help-link"
              onClick={() => {
                setView('settings')
                setStep(1)
              }}
            >
              <CircleHelp size={16} />
              {lang === 'EN' ? 'Connections & API' : 'Интеграции и ключи'}
              <ChevronRight size={14} />
            </button>
            <div className="user-mini">
              <div className="avatar">{userName.slice(0, 1).toUpperCase()}</div>
              <div>
                <strong>{userName}</strong>
                <small>{lang === 'EN' ? 'Home administrator' : 'Администратор дома'}</small>
              </div>
            </div>
          </>
        )}
        {collapsed && (
          <div className="sidebar-bottom-icon">
            <div className="avatar">{userName.slice(0, 1).toUpperCase()}</div>
          </div>
        )}
      </aside>

      {mobileNav && <button className="nav-backdrop" onClick={() => setMobileNav(false)} aria-label="Закрыть меню" />}

      <div className="main-column">
        <header className="topbar">
          <div className="topbar-left">
            <button className="icon-button menu-button" onClick={() => setMobileNav(true)} aria-label="Меню">
              <Menu size={18} />
            </button>
            <button className="icon-button collapse-button" onClick={() => setCollapsed(!collapsed)} aria-label="Свернуть панель">
              <ChevronLeft size={17} />
            </button>
            <div className="breadcrumb">
              <span>J.A.R.V.I.S.</span>
              <ChevronRight size={13} />
              <strong>
                {view === 'dashboard'
                  ? t.dashboard
                  : view === 'live'
                    ? (lang === 'RU' ? 'Live-виджеты' : 'Live HUD')
                    : view === 'automations'
                      ? (lang === 'RU' ? 'Автоматизации' : 'Automations')
                      : view === 'inventory'
                        ? (lang === 'RU' ? 'Склад деталей' : 'Inventory')
                        : view === 'analytics'
                        ? t.analytics
                        : view === 'settings'
                          ? t.settings
                          : t.flasher}
              </strong>
            </div>
          </div>
          <div className="topbar-right">
            <div className="brain-status">
              <span className="live-dot" />
              <span>{state._mock ? t.offline : t.online}</span>
            </div>
            <div className="top-divider" />
            <button
              type="button"
              className="icon-button"
              onClick={toggleTheme}
              title={theme === 'dark' ? (lang === 'RU' ? 'Светлая тема' : 'Light theme') : (lang === 'RU' ? 'Тёмная тема' : 'Dark theme')}
              aria-label="Переключить тему"
            >
              {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            </button>
            <div className="top-divider" />
            <div className="language">
              <Languages size={14} />
              <button className={lang === 'EN' ? 'selected' : ''} onClick={() => setLang('EN')}>
                EN
              </button>
              <span>/</span>
              <button className={lang === 'RU' ? 'selected' : ''} onClick={() => setLang('RU')}>
                RU
              </button>
            </div>
          </div>
        </header>

        <div className="telemetry">
          <div className="telemetry-metrics">
            <span>
              <Cpu size={13} /> LOAD <b>{state.system.load_1m ?? '—'}</b>
            </span>
            <span>
              <Database size={13} /> RAM <b>{state.system.mem_used_pct != null ? `${state.system.mem_used_pct}%` : '—'}</b>
            </span>
            <span>
              <HardDrive size={13} /> DISK <b>{state.system.disk_free_gb != null ? `${state.system.disk_free_gb} GB` : '—'}</b>
            </span>
            <span>
              <Gauge size={13} /> FOCUS{' '}
              <b>{state.focus?.active ? `${Math.ceil(state.focus.remaining_sec / 60)}m` : lang === 'RU' ? 'выкл' : 'off'}</b>
            </span>
          </div>
          <div className="health-pills">
            {serviceEntries.length > 0 ? (
              serviceEntries.map(([name, ok]) => (
                <span key={name} className={`health ${ok ? '' : 'warning'}`}>
                  <i />
                  {name}
                </span>
              ))
            ) : (
              <span className="health">
                <i />
                {onlineCount} services
              </span>
            )}
          </div>
        </div>

        <main className="content">
          {view === 'dashboard' && (
            <>
              <div className="page-heading">
                <div>
                  <div className="eyebrow">
                    <span className="heading-line" />
                    {eyebrow}
                  </div>
                  <h1>{title}</h1>
                  <p>{subtitle}</p>
                </div>
                <button className="refresh-button" onClick={() => void loadAll(false)}>
                  <RefreshCw size={14} /> {t.refresh}
                </button>
              </div>

              <div className="quick-actions">
                <div className="quick-label">
                  <Zap size={14} />
                  <span>{t.quickModes}</span>
                </div>
                <button className={`mode-chip ${night ? 'mode-active' : ''}`} onClick={() => void handleModeToggle({ night_mode: !night })}>
                  <Moon size={14} />
                  {t.nightMode}
                  <span className="mode-indicator" />
                </button>
                <button className={`mode-chip ${dnd ? 'mode-active' : ''}`} onClick={() => void handleModeToggle({ dnd_mode: !dnd })}>
                  <AlarmClock size={14} />
                  {t.dndMode}
                  <span className="mode-indicator" />
                </button>
                <button className={`mode-chip ${autoNight ? 'mode-active' : ''}`} onClick={() => void handleModeToggle({ night_auto: !autoNight })}>
                  <Sun size={14} />
                  {t.autoNight}
                  <span className="mode-indicator" />
                </button>
                <button className="mode-chip" onClick={() => void handleFlushDnd()}>
                  <Send size={13} />
                  {t.flushBtn}
                </button>
                <button className="mode-chip" onClick={() => void handleTestTelegram()}>
                  <Radio size={13} />
                  {t.testTg}
                </button>
                <button className={`mode-chip ${guardEnabled ? 'mode-active' : ''}`} onClick={() => void handleToggleGuard()}>
                  <Shield size={13} />
                  {lang === 'RU' ? 'Охрана' : 'Guard'}
                  {guardNoise !== null && <span style={{ opacity: 0.72, fontSize: 12 }}>({guardNoise.toFixed(0)} дБ)</span>}
                  <span className="mode-indicator" />
                </button>
                <div
                  className="mode-chip"
                  style={{ cursor: 'default', gap: 8, paddingInline: 12 }}
                  title={lang === 'RU' ? 'Яркость дисплея колонки (GC9A01)' : 'Speaker display brightness'}
                >
                  <Sun size={13} />
                  <span>{lang === 'RU' ? 'Экран' : 'Display'}</span>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    value={dispBri}
                    aria-label={lang === 'RU' ? 'Яркость дисплея' : 'Display brightness'}
                    onChange={(e) => setDispBri(Number(e.target.value))}
                    onMouseUp={(e) => handleDisplayBrightnessChange(Number((e.target as HTMLInputElement).value))}
                    onTouchEnd={(e) => handleDisplayBrightnessChange(Number((e.target as HTMLInputElement).value))}
                    onKeyUp={(e) => handleDisplayBrightnessChange(Number((e.target as HTMLInputElement).value))}
                    style={{ width: 88, accentColor: '#7c3aed', cursor: 'pointer' }}
                  />
                  <b style={{ minWidth: 34, textAlign: 'right', fontSize: 12 }}>{dispBri}%</b>
                </div>
              </div>

              <div className="dashboard-grid">
                <Panel
                  title={t.profile}
                  icon={LockKeyhole}
                  action={
                    <button className="text-action" onClick={() => setShowAddProfile(!showAddProfile)}>
                      <Plus size={14} />
                      {t.add}
                    </button>
                  }
                >
                  {showAddProfile && (
                    <div className="memory-form" style={{ marginBottom: 10 }}>
                      <input
                        placeholder={lang === 'RU' ? 'Ключ (напр. work)' : 'Key'}
                        value={profKey}
                        onChange={(e) => setProfKey(e.target.value)}
                      />
                      <input
                        placeholder={lang === 'RU' ? 'Значение' : 'Value'}
                        value={profVal}
                        onChange={(e) => setProfVal(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && void handleAddProfile()}
                      />
                      <button type="button" onClick={() => void handleAddProfile()} aria-label={t.add}>
                        <Check size={15} />
                      </button>
                    </div>
                  )}
                  <div className="profile-list">
                    {state.profile.length === 0 ? (
                      <p style={{ color: '#86868b', fontSize: 13.5 }}>{lang === 'RU' ? 'Пока пусто' : 'Empty'}</p>
                    ) : (
                      state.profile.map((item) => (
                        <div className="profile-row" key={item.key_name}>
                          <span>{item.key_name}</span>
                          <strong>{item.value_text}</strong>
                          <button
                            aria-label={`Delete ${item.key_name}`}
                            onClick={() => void deleteProfile(item.key_name).then(() => loadAll(true))}
                          >
                            <X size={14} />
                          </button>
                        </div>
                      ))
                    )}
                  </div>
                </Panel>

                <Panel
                  title={t.memory}
                  icon={Brain}
                  action={
                    <span className="count-pill">
                      {state.memories.length} · RAG {state.memories_with_vectors}
                    </span>
                  }
                >
                  <div className="memory-form">
                    <input
                      aria-label={t.remember}
                      placeholder={t.remember}
                      value={factInput}
                      onChange={(e) => setFactInput(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && !e.nativeEvent.isComposing && void handleAddFact()}
                    />
                    <button onClick={() => void handleAddFact()} aria-label={t.add}>
                      <Plus size={16} />
                    </button>
                  </div>
                  <div className="search-box">
                    <Search size={14} />
                    <input aria-label={t.search} placeholder={t.search} value={query} onChange={(e) => setQuery(e.target.value)} />
                    <span>⌘ K</span>
                  </div>
                  <div className="fact-list">
                    {filteredMemories.length === 0 ? (
                      <p style={{ color: '#86868b', fontSize: 13.5, paddingTop: 8 }}>{lang === 'RU' ? 'Факты не найдены' : 'No facts'}</p>
                    ) : (
                      filteredMemories.map((item) => (
                        <div className="fact-row" key={item.id}>
                          <div className="fact-bullet" />
                          <div>
                            <p>{item.fact}</p>
                            <small>
                              {item.has_vector ? 'VECTOR RAG' : 'TEXT'}
                              {item.created_at ? ` · ${item.created_at.slice(0, 10)}` : ''}
                            </small>
                          </div>
                          <button
                            aria-label="Удалить факт"
                            onClick={() => void deleteMemory(item.id).then(() => loadAll(true))}
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      ))
                    )}
                  </div>
                </Panel>

                <Panel
                  title={t.pronunciation}
                  icon={Volume2}
                  action={<span className="count-pill">{pronEntries.length}</span>}
                >
                  {showAddPron && (
                    <div className="memory-form" style={{ marginBottom: 10 }}>
                      <input
                        placeholder={lang === 'RU' ? 'Слово (Artrax)' : 'Word'}
                        value={pronWord}
                        onChange={(e) => setPronWord(e.target.value)}
                      />
                      <input
                        placeholder={lang === 'RU' ? 'Ударение (а+ртракс)' : 'Reading'}
                        value={pronVal}
                        onChange={(e) => setPronVal(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && void handleAddPron()}
                      />
                      <button type="button" onClick={() => void handleAddPron()} aria-label={t.add}>
                        <Check size={15} />
                      </button>
                    </div>
                  )}
                  <div className="fact-list">
                    {pronEntries.length === 0 ? (
                      <p style={{ color: '#86868b', fontSize: 13.5 }}>{lang === 'RU' ? 'Словарь пуст' : 'Dictionary empty'}</p>
                    ) : (
                      pronEntries.map(([word, reading]) => (
                        <div className="pronunciation-row" key={word}>
                          <div>
                            <strong>{word}</strong>
                            <span>{reading}</span>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <span className="phonetic-tag">PIPER</span>
                            <button
                              className="remove-skill"
                              aria-label={`Удалить ${word}`}
                              onClick={() => void deletePronunciation(word).then(() => loadAll(true))}
                            >
                              <Trash2 size={13} />
                            </button>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                  <button className="add-row" onClick={() => setShowAddPron(!showAddPron)}>
                    <Plus size={14} /> {showAddPron ? t.cancel : lang === 'RU' ? 'Добавить произношение' : 'Add pronunciation'}
                  </button>

                  <div style={{ borderTop: '1px solid rgba(0,0,0,0.06)', marginTop: 14, paddingTop: 12 }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
                      <strong style={{ fontSize: 13 }}>{lang === 'RU' ? 'Алиасы исполнителей (STT)' : 'Artist STT aliases'}</strong>
                      <span className="count-pill">{(state.artist_aliases || []).length}</span>
                    </div>
                    {showAddAlias && (
                      <div className="memory-form" style={{ marginBottom: 8 }}>
                        <input
                          placeholder={lang === 'RU' ? 'Как слышит (алленфил)' : 'Heard alias'}
                          value={aliasInput}
                          onChange={(e) => setAliasInput(e.target.value)}
                        />
                        <input
                          placeholder={lang === 'RU' ? 'Артист (Aly & Fila)' : 'Canonical artist'}
                          value={aliasCanon}
                          onChange={(e) => setAliasCanon(e.target.value)}
                          onKeyDown={(e) => e.key === 'Enter' && void handleAddAlias()}
                        />
                        <button type="button" onClick={() => void handleAddAlias()} aria-label={t.add}>
                          <Check size={15} />
                        </button>
                      </div>
                    )}
                    <div className="fact-list" style={{ maxHeight: 170, overflowY: 'auto' }}>
                      {(state.artist_aliases || []).map((al) => (
                        <div className="pronunciation-row" key={al.id}>
                          <div>
                            <strong>{al.alias_text}</strong>
                            <span>→ {al.canonical_artist}</span>
                          </div>
                          <button
                            className="remove-skill"
                            aria-label={`Удалить ${al.alias_text}`}
                            onClick={() => void deleteArtistAlias(al.id).then(() => loadAll(true))}
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      ))}
                    </div>
                    <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
                      <button className="add-row" style={{ marginTop: 0 }} onClick={() => setShowAddAlias(!showAddAlias)}>
                        <Plus size={14} /> {showAddAlias ? t.cancel : lang === 'RU' ? 'Добавить алиас' : 'Add alias'}
                      </button>
                      <button
                        className="add-row"
                        style={{ marginTop: 0 }}
                        disabled={backupBusy}
                        onClick={() => void handleCreateBackup()}
                      >
                        <Check size={14} />{' '}
                        {backupBusy
                          ? (lang === 'RU' ? 'Бэкап…' : 'Backing up…')
                          : (lang === 'RU' ? `Бэкап БД (${(state.backups || []).length})` : `Backup DB (${(state.backups || []).length})`)}
                      </button>
                    </div>
                  </div>
                </Panel>

                <Panel
                  title={t.schedule}
                  icon={AlarmClock}
                  action={
                    <button className="text-action" onClick={() => setShowAddAlarm(!showAddAlarm)}>
                      <Plus size={14} />
                      {showAddAlarm ? t.cancel : t.add}
                    </button>
                  }
                >
                  {showAddAlarm && (
                    <div className="memory-form" style={{ marginBottom: 10 }}>
                      <input type="time" value={alarmTime} onChange={(e) => setAlarmTime(e.target.value)} style={{ maxWidth: 110 }} />
                      <input
                        placeholder={lang === 'RU' ? 'Название будильника' : 'Alarm label'}
                        value={alarmLabel}
                        onChange={(e) => setAlarmLabel(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && void handleCreateAlarm()}
                      />
                      <button type="button" onClick={() => void handleCreateAlarm()} aria-label={t.add}>
                        <Check size={15} />
                      </button>
                    </div>
                  )}
                  <div className="reminder-list">
                    {allAlarms.map((al) => (
                      <div className="reminder-row" key={`al-${al.id}`}>
                        <span className="reminder-icon">
                          <AlarmClock size={15} />
                        </span>
                        <div className="reminder-copy">
                          <strong>
                            {al.time_hhmm} · {al.label || (lang === 'RU' ? 'Будильник' : 'Alarm')}
                          </strong>
                          <small>{al.weekdays ? `Дни: ${al.weekdays}` : lang === 'RU' ? 'Однократный' : 'One-time'}</small>
                        </div>
                        <span className="kind-tag">ALARM</span>
                        <Toggle
                          checked={Boolean(al.enabled)}
                          label={`Toggle ${al.time_hhmm}`}
                          onChange={() => void toggleAlarm(al.id).then(() => loadAll(true))}
                        />
                        <button
                          className="remove-skill"
                          aria-label="Удалить будильник"
                          onClick={() => void deleteAlarm(al.id).then(() => loadAll(true))}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    ))}
                    {state.reminders.map((rm) => (
                      <div className="reminder-row" key={`rm-${rm.id}`}>
                        <span className="reminder-icon reminder-1">
                          <AlarmClock size={15} />
                        </span>
                        <div className="reminder-copy">
                          <strong>{rm.text}</strong>
                          <small>{rm.trigger_str}</small>
                        </div>
                        <span className="kind-tag">REMINDER</span>
                        <button
                          className="remove-skill"
                          aria-label="Удалить напоминание"
                          onClick={() => void deleteReminder(rm.id).then(() => loadAll(true))}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    ))}
                    {state.scheduled_actions.map((ac) => (
                      <div className="reminder-row" key={`ac-${ac.id}`}>
                        <span className="reminder-icon reminder-2">
                          <Zap size={15} />
                        </span>
                        <div className="reminder-copy">
                          <strong>{ac.command_text}</strong>
                          <small>{ac.trigger_str}</small>
                        </div>
                        <span className="kind-tag">ACTION</span>
                        <button
                          className="remove-skill"
                          aria-label="Отменить команду"
                          onClick={() => void deleteScheduledAction(ac.id).then(() => loadAll(true))}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    ))}
                    {allAlarms.length === 0 && state.reminders.length === 0 && state.scheduled_actions.length === 0 && (
                      <p style={{ color: '#86868b', fontSize: 13.5 }}>
                        {lang === 'RU' ? 'Активных будильников и напоминаний нет' : 'No active alarms or reminders'}
                      </p>
                    )}
                  </div>
                  <div className="memory-form" style={{ marginTop: 12, marginBottom: 0 }}>
                    <Globe2 size={15} style={{ marginLeft: 12, color: '#86868b', flexShrink: 0 }} />
                    <input
                      placeholder={lang === 'RU' ? 'ICS URL календаря для брифинга' : 'External ICS calendar URL'}
                      value={calUrl}
                      onChange={(e) => setCalUrl(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && void handleSaveCalendar()}
                    />
                    <button type="button" onClick={() => void handleSaveCalendar()} aria-label={t.save}>
                      <Check size={15} />
                    </button>
                  </div>
                </Panel>

                <Panel
                  title={t.buffer}
                  icon={Moon}
                  action={
                    <button className="text-action" onClick={() => void handleFlushDnd()}>
                      {t.flush}
                    </button>
                  }
                >
                  <div className="buffer-summary">
                    <div className="buffer-count">{String(state.deferred_notifications.length).padStart(2, '0')}</div>
                    <div>
                      <strong>
                        {dnd || night
                          ? lang === 'RU'
                            ? 'Отложено до утра / снятия DND'
                            : 'Deferred until morning'
                          : lang === 'RU'
                            ? 'Буфер уведомлений'
                            : 'Notification buffer'}
                      </strong>
                      <small>{lang === 'RU' ? 'Доставка в Telegram и на колонку' : 'Next delivery at 07:00 or manual flush'}</small>
                    </div>
                    <span className="buffer-status">{dnd || night ? 'ACTIVE' : 'READY'}</span>
                  </div>
                  {state.deferred_notifications.length === 0 ? (
                    <p style={{ color: '#86868b', fontSize: 13.5 }}>{lang === 'RU' ? 'Очередь пуста' : 'No deferred notifications'}</p>
                  ) : (
                    state.deferred_notifications.map((n) => (
                      <div className="buffer-message" key={n.id}>
                        <span className="message-dot amber" />
                        <span>
                          <b>{n.source}:</b> {n.text}
                        </span>
                        <small>{n.created_at?.slice(11, 16) || ''}</small>
                      </div>
                    ))
                  )}
                </Panel>

                <Panel title={t.dialogues} icon={Activity}>
                  {turns.length === 0 ? (
                    <p style={{ color: '#86868b', fontSize: 13.5 }}>{lang === 'RU' ? 'История диалогов за сутки пуста' : 'No recent turns'}</p>
                  ) : (
                    <div className="fact-list" style={{ maxHeight: showAllTurns ? 480 : 170 }}>
                      {turns.map((turn, idx) => {
                        const isAi = turn.role !== 'user'
                        return (
                          <div className={`dialogue ${isAi ? 'assistant-dialogue' : ''}`} key={`${turn.ts}-${idx}`}>
                            <div className={`dialogue-avatar ${isAi ? 'ai-avatar' : 'user-avatar'}`}>
                              {isAi ? <Sparkles size={13} /> : userName.slice(0, 1).toUpperCase()}
                            </div>
                            <div>
                              <div className="dialogue-meta">
                                <strong>{isAi ? 'J.A.R.V.I.S.' : userName}</strong>
                                <span>{formatTurnTime(turn.ts, lang)}</span>
                              </div>
                              <p>{turn.text}</p>
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}
                  {state.recent_turns.length > 4 && (
                    <button className="see-dialogues" onClick={() => setShowAllTurns(!showAllTurns)}>
                      {showAllTurns ? t.collapse : `${t.viewAll} (${state.recent_turns.length})`}
                      <ChevronRight size={14} />
                    </button>
                  )}
                </Panel>

                <Panel title={t.skills} icon={Sparkles} className="skills-panel">
                  <div className="skill-prompt">
                    <input
                      aria-label={t.generate}
                      placeholder={
                        lang === 'RU'
                          ? 'Опишите новый навык (например: сколько дней до нового года)…'
                          : 'Describe a skill, e.g. days until New Year…'
                      }
                      value={skillPrompt}
                      onChange={(e) => setSkillPrompt(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && void handleCreateSkill()}
                    />
                    <button onClick={() => void handleCreateSkill()} disabled={skillBusy}>
                      {skillBusy ? <LoaderCircle size={13} className="spin" /> : <Sparkles size={13} />}
                      {skillBusy ? (lang === 'RU' ? 'Пишу код…' : 'Building…') : t.generate}
                    </button>
                  </div>
                  {state.skills.length === 0 ? (
                    <p style={{ color: '#86868b', fontSize: 13.5, margin: 0 }}>
                      {lang === 'RU' ? 'Самописных навыков пока нет' : 'No custom skills yet'}
                    </p>
                  ) : (
                    state.skills.map((sk) => (
                      <div className="skill-row" key={sk.id}>
                        <span className="skill-glyph">
                          <ListTodo size={16} />
                        </span>
                        <div>
                          <strong>{sk.title}</strong>
                          <small>
                            {(sk.triggers || []).slice(0, 3).join(', ') || sk.slug} · hits: {sk.hit_count ?? 0}
                          </small>
                        </div>
                        <Toggle
                          checked={Boolean(sk.enabled)}
                          label={`Toggle ${sk.title}`}
                          onChange={() => void toggleSkill(sk.id).then(() => loadAll(true))}
                        />
                        <button
                          className="remove-skill"
                          aria-label="Удалить навык"
                          onClick={() => void deleteSkill(sk.id).then(() => loadAll(true))}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    ))
                  )}
                </Panel>

                <Panel
                  title={lang === 'RU' ? 'Музыка и Интерком' : 'Music & Intercom'}
                  icon={Music}
                  action={
                    <span style={{ fontSize: 12.5, color: '#86868b', fontWeight: 500 }}>
                      {media?.state === 'playing' ? 'PLAYING' : media?.state?.toUpperCase() || 'IDLE'}
                    </span>
                  }
                >
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
                      <div style={{ minWidth: 0 }}>
                        <div style={{ fontWeight: 600, fontSize: 15, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                          {media?.title || (lang === 'RU' ? 'Музыка на паузе' : 'Nothing playing')}
                        </div>
                        <div style={{ color: '#86868b', fontSize: 13.5 }}>
                          {media?.artist || (lang === 'RU' ? 'Скажите «Джарвис, включи музыку»' : 'Say "Jarvis, play music"')}
                        </div>
                        {media?.up_next && (
                          <div style={{ color: '#86868b', fontSize: 12, marginTop: 2, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {lang === 'RU' ? 'Далее: ' : 'Up next: '}
                            {media.up_next.artist ? `${media.up_next.artist} — ` : ''}
                            {media.up_next.title}
                          </div>
                        )}
                      </div>
                      <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
                        <button className="mode-chip" disabled={mediaBusy} title="Play / Pause" onClick={() => void handleMediaAction('play_pause')}>
                          {media?.state === 'playing' ? <Pause size={14} /> : <Play size={14} />}
                        </button>
                        <button className="mode-chip" disabled={mediaBusy} title="Stop" onClick={() => void handleMediaAction('stop')}>
                          <Square size={14} />
                        </button>
                        <button className="mode-chip" disabled={mediaBusy} title="Next" onClick={() => void handleMediaAction('next')}>
                          <SkipForward size={14} />
                        </button>
                        <button className="mode-chip" disabled={mediaBusy} title="Like" onClick={() => void handleMediaAction('like')}>
                          <Heart size={14} />
                        </button>
                        <button className="mode-chip" disabled={mediaBusy} title="Dislike" onClick={() => void handleMediaAction('dislike')}>
                          <ThumbsDown size={14} />
                        </button>
                      </div>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <Volume2 size={15} style={{ color: '#86868b', flexShrink: 0 }} />
                      <input
                        type="range"
                        min={0}
                        max={100}
                        value={volDraft ?? media?.volume_pct ?? 50}
                        onChange={(e) => {
                          const v = Number(e.target.value)
                          volHoldUntilRef.current = Date.now() + 4000
                          setVolDraft(v)
                          setState((prev) => ({
                            ...prev,
                            media: {
                              entity_id: prev.media?.entity_id || 'media_player.dzharvis_kolonka_test_kolonka',
                              state: prev.media?.state || 'idle',
                              title: prev.media?.title || '',
                              artist: prev.media?.artist || '',
                              volume_pct: v,
                            },
                          }))
                          if (volDebounceRef.current !== null) window.clearTimeout(volDebounceRef.current)
                          volDebounceRef.current = window.setTimeout(() => commitVolume(v), 250)
                        }}
                        onPointerUp={(e) => commitVolume(Number((e.target as HTMLInputElement).value))}
                        onKeyUp={(e) => commitVolume(Number((e.target as HTMLInputElement).value))}
                        style={{ flex: 1, accentColor: '#0071e3' }}
                      />
                      <span style={{ fontSize: 13, color: '#6e6e73', width: 38, textAlign: 'right' }}>{volDraft ?? media?.volume_pct ?? 50}%</span>
                      <button className="mode-chip" onClick={() => void handleMediaAction('play_favorites')}>
                        <Heart size={12} />
                        {lang === 'RU' ? `Любимые (${state.liked_tracks?.length ?? 0})` : `Liked (${state.liked_tracks?.length ?? 0})`}
                      </button>
                    </div>

                    <div style={{ borderTop: '1px solid rgba(0,0,0,0.06)', paddingTop: 10 }}>
                      <div style={{ fontSize: 13, fontWeight: 500, color: '#6e6e73', marginBottom: 6 }}>
                        {lang === 'RU' ? 'Интерком на колонку' : 'Speaker Intercom'}
                      </div>
                      <div className="skill-prompt" style={{ marginBottom: 0 }}>
                        <input
                          aria-label={lang === 'RU' ? 'Объявление на колонку' : 'Speaker announcement'}
                          placeholder={lang === 'RU' ? 'Сказать вслух дома: Ужин готов!' : 'Announce on speaker…'}
                          value={intercomText}
                          onChange={(e) => setIntercomText(e.target.value)}
                          onKeyDown={(e) => e.key === 'Enter' && void handleIntercomSpeak()}
                        />
                        <button onClick={() => void handleIntercomSpeak()} disabled={intercomBusy}>
                          <Send size={13} />
                          {lang === 'RU' ? 'Сказать' : 'Speak'}
                        </button>
                        <button
                          className={recordingIntercom ? 'mode-active' : ''}
                          style={recordingIntercom ? { background: '#ff3b30', color: '#fff' } : undefined}
                          onClick={() => void handleToggleIntercomRecord()}
                          disabled={intercomBusy}
                          title={lang === 'RU' ? 'Записать и воспроизвести вашим голосом' : 'Record voice broadcast'}
                        >
                          <Mic size={13} />
                          {recordingIntercom ? (lang === 'RU' ? 'Стоп' : 'Stop') : lang === 'RU' ? 'Голос' : 'Voice'}
                        </button>
                      </div>
                    </div>

                    <div style={{ borderTop: '1px solid rgba(0,0,0,0.06)', paddingTop: 10, display: 'flex', alignItems: 'center', gap: 10 }}>
                      <Shield size={14} style={{ color: guardEnabled ? '#34c759' : '#86868b', flexShrink: 0 }} />
                      <span style={{ fontSize: 13, color: '#6e6e73', whiteSpace: 'nowrap' }}>
                        {lang === 'RU' ? 'Порог охраны:' : 'Guard threshold:'} {Math.round(state.guard?.threshold_db ?? -38)} dB
                      </span>
                      <input
                        type="range"
                        min={-55}
                        max={-15}
                        step={1}
                        value={Math.round(state.guard?.threshold_db ?? -38)}
                        onChange={(e) => {
                          const v = Number(e.target.value)
                          setState((prev) => ({
                            ...prev,
                            guard: { enabled: prev.guard?.enabled ?? false, threshold_db: v, noise_db: prev.guard?.noise_db ?? null },
                          }))
                        }}
                        onMouseUp={(e) =>
                          void setGuardConfig({ threshold_db: Number((e.target as HTMLInputElement).value) }).then((res) =>
                            setState((prev) => ({ ...prev, guard: { enabled: res.enabled, threshold_db: res.threshold_db, noise_db: res.noise_db } })),
                          )
                        }
                        onTouchEnd={(e) =>
                          void setGuardConfig({ threshold_db: Number((e.target as HTMLInputElement).value) }).then((res) =>
                            setState((prev) => ({ ...prev, guard: { enabled: res.enabled, threshold_db: res.threshold_db, noise_db: res.noise_db } })),
                          )
                        }
                        style={{ flex: 1, accentColor: '#34c759' }}
                      />
                      <span style={{ fontSize: 12.5, color: '#86868b', whiteSpace: 'nowrap' }}>
                        {guardNoise !== null ? `${guardNoise.toFixed(0)} dB` : '—'}
                      </span>
                    </div>
                  </div>
                </Panel>
              </div>

              <div className="bottom-note">
                <Shield size={14} />
                <span>{lang === 'RU' ? 'Локальное хранилище · Все данные остаются в вашей сети' : 'Your home data stays on your network'}</span>
                <span className="note-dot">·</span>
                <span>{lang === 'RU' ? `Навыков: ${state.skills.length}` : `Skills: ${state.skills.length}`}</span>
                <button onClick={() => setView('settings')}>
                  {lang === 'RU' ? 'Параметры подключений' : 'Connection details'} <ChevronRight size={13} />
                </button>
              </div>
            </>
          )}

          {view === 'live' && <LiveWidgets notify={notify} />}

          {view === 'automations' && (
            <AutomationBuilder
              routines={routines}
              onRoutinesChange={(next) => setState((prev) => ({ ...prev, routines: next }))}
              notify={notify}
            />
          )}

          {view === 'inventory' && <PartsInventory notify={notify} />}

          {view === 'analytics' && (
            <>
              <div className="page-heading subpage-heading">
                <div>
                  <div className="eyebrow">REAL-TIME TELEMETRY · SPEAKER ID · ADAPTIVE WAKE</div>
                  <h1>{t.analytics}</h1>
                  <p>
                    {lang === 'RU'
                      ? 'Идентификация голоса, авто-адаптация порога под музыку, график шума за 24 ч и живая лента задержек.'
                      : 'Voice identification, adaptive music threshold, 24h noise floor and live latency feed.'}
                  </p>
                </div>
                <button className="refresh-button" onClick={() => void loadAnalytics()}>
                  <RefreshCw size={14} />
                  {t.refresh}
                </button>
              </div>

              <div className="dashboard-grid">
                <Panel
                  title={lang === 'RU' ? 'Распознавание голоса (Speaker ID)' : 'Voice Recognition (Speaker ID)'}
                  icon={UserCheck}
                  action={
                    <span style={{ fontSize: 12.5, color: '#86868b', fontWeight: 500 }}>
                      {(analytics?.voice_profiles ?? []).length} {lang === 'RU' ? 'проф.' : 'profiles'}
                    </span>
                  }
                >
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <div
                      style={{
                        padding: '10px 12px',
                        borderRadius: 12,
                        background: 'rgba(0, 113, 227, 0.06)',
                        fontSize: 13.5,
                        color: '#1d1d1f',
                        display: 'flex',
                        flexWrap: 'wrap',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                      }}
                    >
                      <div>
                        {analytics?.last_sample?.ready ? (
                          <>
                            <strong>{lang === 'RU' ? 'Последняя фраза готова:' : 'Latest phrase ready:'}</strong>{' '}
                            {analytics.last_sample.duration_sec}s
                            {analytics.last_sample.rms_dbfs !== null ? ` · ${analytics.last_sample.rms_dbfs} dBFS` : ''}
                            {analytics.last_sample.matched_speaker
                              ? ` · ${analytics.last_sample.matched_speaker} (${Math.round((analytics.last_sample.matched_score ?? 0) * 100)}%)`
                              : ''}
                          </>
                        ) : (
                          <span style={{ color: '#6e6e73' }}>
                            {lang === 'RU'
                              ? 'Скажите любую фразу колонке (≥ 0.5 сек), чтобы захватить образец голоса.'
                              : 'Speak any phrase (≥ 0.5s) to capture a voice sample.'}
                          </span>
                        )}
                      </div>
                      {analytics?.last_sample?.ready && (analytics?.voice_profiles ?? []).length > 0 && (
                        <button
                          type="button"
                          disabled={enrollBusy}
                          style={{
                            border: '1px solid rgba(0,113,227,0.35)',
                            background: '#fff',
                            color: '#0071e3',
                            borderRadius: 8,
                            padding: '4px 10px',
                            fontSize: 12.5,
                            fontWeight: 600,
                            cursor: 'pointer',
                          }}
                          onClick={async () => {
                            const list = analytics?.voice_profiles ?? []
                            const ownerProf = list.find((p) => p.role === 'owner') || list[0]
                            if (!ownerProf) return
                            setEnrollBusy(true)
                            try {
                              const res = await enrollVoiceProfile(ownerProf.name, ownerProf.role)
                              if (res.ok) {
                                setAnalytics(res)
                                notify(
                                  lang === 'RU'
                                    ? `Образец добавлен в профиль «${ownerProf.name}»`
                                    : `Sample added to ${ownerProf.name}`,
                                )
                              } else {
                                notify(res.error || 'Enroll failed')
                              }
                            } catch (err) {
                              notify(err instanceof Error ? err.message : 'Ошибка')
                            } finally {
                              setEnrollBusy(false)
                            }
                          }}
                        >
                          {lang === 'RU'
                            ? `Это я (${((analytics.voice_profiles ?? []).find((p) => p.role === 'owner') || (analytics.voice_profiles ?? [])[0])?.name})`
                            : 'This is me'}
                        </button>
                      )}
                    </div>

                    <div className="skill-prompt" style={{ marginBottom: 0 }}>
                      <input
                        placeholder={lang === 'RU' ? 'Имя (напр. Сергей)' : 'Name'}
                        value={enrollName}
                        onChange={(e) => setEnrollName(e.target.value)}
                      />
                      <select
                        value={enrollRole}
                        onChange={(e) => setEnrollRole(e.target.value as 'owner' | 'family' | 'guest')}
                        style={{
                          border: '1px solid rgba(0,0,0,0.1)',
                          borderRadius: 10,
                          padding: '0 8px',
                          background: '#fff',
                          fontSize: 13.5,
                        }}
                      >
                        <option value="owner">{lang === 'RU' ? 'Владелец' : 'Owner'}</option>
                        <option value="family">{lang === 'RU' ? 'Семья' : 'Family'}</option>
                        <option value="guest">{lang === 'RU' ? 'Гость' : 'Guest'}</option>
                      </select>
                      <button
                        disabled={enrollBusy || !enrollName.trim()}
                        onClick={async () => {
                          setEnrollBusy(true)
                          try {
                            const res = await enrollVoiceProfile(enrollName.trim(), enrollRole)
                            if (res.ok) {
                              setAnalytics(res)
                              setEnrollName('')
                              notify(lang === 'RU' ? 'Голосовой профиль сохранён' : 'Voice profile saved')
                            } else {
                              notify(res.error || 'Enroll failed')
                            }
                          } catch (err) {
                            notify(err instanceof Error ? err.message : 'Ошибка сохранения профиля')
                          } finally {
                            setEnrollBusy(false)
                          }
                        }}
                      >
                        <Plus size={13} />
                        {lang === 'RU' ? 'Запомнить' : 'Enroll'}
                      </button>
                    </div>

                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 13.5 }}>
                      <span>{lang === 'RU' ? 'Ограничивать SSH и охрану для гостей' : 'Restrict sensitive commands for guests'}</span>
                      <Toggle
                        checked={analytics?.guest_guard ?? true}
                        label="Toggle guest guard"
                        onChange={() =>
                          void setVoiceConfig({ guest_guard: !(analytics?.guest_guard ?? true) }).then((r) => {
                            if (r.ok) setAnalytics(r)
                          })
                        }
                      />
                    </div>

                    {(analytics?.voice_profiles ?? []).map((vp) => (
                      <div className="skill-row" key={vp.id}>
                        <span className="skill-glyph">
                          <Users size={15} />
                        </span>
                        <div>
                          <strong>{vp.name}</strong>
                          <small>
                            {vp.role === 'owner' ? 'Владелец' : vp.role === 'family' ? 'Семья' : 'Гость'} · образцов: {vp.samples_count}
                          </small>
                        </div>
                        <button
                          className="remove-skill"
                          aria-label="Delete voice profile"
                          onClick={() =>
                            void deleteVoiceProfile(vp.id).then((r) => {
                              if (r.ok) setAnalytics(r)
                            })
                          }
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    ))}
                  </div>
                </Panel>

                <Panel
                  title={lang === 'RU' ? 'Адаптивный порог под музыку' : 'Adaptive Wake Threshold'}
                  icon={Gauge}
                  action={
                    <span
                      style={{
                        fontSize: 12.5,
                        fontWeight: 600,
                        color: analytics?.adaptive_wake?.playing ? '#0071e3' : '#86868b',
                      }}
                    >
                      {analytics?.adaptive_wake?.playing ? 'MUSIC ON' : 'QUIET'} · {analytics?.adaptive_wake?.active_cutoff ?? 78}%
                    </span>
                  }
                >
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 14 }}>
                      <span>
                        {lang === 'RU'
                          ? 'Автоматически повышать чуткость при игре музыки'
                          : 'Auto-boost sensitivity while music plays'}
                      </span>
                      <Toggle
                        checked={analytics?.adaptive_wake?.enabled ?? true}
                        label="Toggle adaptive wake"
                        onChange={() =>
                          void setAdaptiveWake({ enabled: !(analytics?.adaptive_wake?.enabled ?? true) }).then((r) => {
                            if (r.ok) setAnalytics(r)
                          })
                        }
                      />
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <span style={{ fontSize: 13.5, width: 145, color: '#6e6e73' }}>
                        {lang === 'RU' ? 'В тишине:' : 'Quiet baseline:'}{' '}
                        <b>{analytics?.adaptive_wake?.base_cutoff ?? 92}%</b>
                      </span>
                      <input
                        type="range"
                        min={55}
                        max={98}
                        value={analytics?.adaptive_wake?.base_cutoff ?? 92}
                        onChange={(e) => {
                          const v = Number(e.target.value)
                          setAnalytics((prev) =>
                            prev ? { ...prev, adaptive_wake: { ...prev.adaptive_wake, base_cutoff: v } } : prev,
                          )
                        }}
                        onMouseUp={(e) =>
                          void setAdaptiveWake({ base_cutoff: Number((e.target as HTMLInputElement).value) }).then((r) => {
                            if (r.ok) setAnalytics(r)
                          })
                        }
                        style={{ flex: 1, accentColor: '#0071e3' }}
                      />
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <span style={{ fontSize: 13.5, width: 145, color: '#6e6e73' }}>
                        {lang === 'RU' ? 'При музыке:' : 'During music:'}{' '}
                        <b>{analytics?.adaptive_wake?.music_cutoff ?? 86}%</b>
                      </span>
                      <input
                        type="range"
                        min={55}
                        max={95}
                        value={analytics?.adaptive_wake?.music_cutoff ?? 86}
                        onChange={(e) => {
                          const v = Number(e.target.value)
                          setAnalytics((prev) =>
                            prev ? { ...prev, adaptive_wake: { ...prev.adaptive_wake, music_cutoff: v } } : prev,
                          )
                        }}
                        onMouseUp={(e) =>
                          void setAdaptiveWake({ music_cutoff: Number((e.target as HTMLInputElement).value) }).then((r) => {
                            if (r.ok) setAnalytics(r)
                          })
                        }
                        style={{ flex: 1, accentColor: '#34c759' }}
                      />
                    </div>

                    <p style={{ margin: 0, fontSize: 13, color: '#86868b', lineHeight: 1.45 }}>
                      {lang === 'RU'
                        ? 'Во время воспроизведения музыки порог снижается (колонке проще услышать «Джарвис»), а через 6 сек после паузы возвращается обратно.'
                        : 'Lowers threshold while music plays so wake word triggers easily, and restores 6s after pause.'}
                    </p>
                  </div>
                </Panel>

                <Panel
                  title={lang === 'RU' ? 'Уровень шума в комнате (24 ч)' : 'Room Noise Floor (24h)'}
                  icon={Volume2}
                  action={
                    <span style={{ fontSize: 12.5, color: '#86868b' }}>
                      {state.guard?.noise_db !== null && state.guard?.noise_db !== undefined ? `${state.guard.noise_db} dBFS` : '—'}
                    </span>
                  }
                >
                  {(() => {
                    const pts = analytics?.noise_history ?? []
                    const thr = state.guard?.threshold_db ?? -38
                    const minDb = -80
                    const maxDb = -10
                    const mapY = (db: number) => 136 - ((Math.max(minDb, Math.min(maxDb, db)) - minDb) / (maxDb - minDb)) * 116
                    if (pts.length < 2) {
                      return (
                        <p style={{ color: '#86868b', fontSize: 13.5, margin: 0 }}>
                          {lang === 'RU'
                            ? 'Накапливаем замеры датчика шума (обновление каждые ~40 сек)…'
                            : 'Collecting noise samples…'}
                        </p>
                      )
                    }
                    const poly = pts
                      .map((p, idx) => `${((idx / (pts.length - 1)) * 580 + 10).toFixed(1)},${mapY(p.db).toFixed(1)}`)
                      .join(' ')
                    const thrY = mapY(thr)
                    const maxSeen = Math.max(...pts.map((p) => p.db))
                    const minSeen = Math.min(...pts.map((p) => p.db))
                    return (
                      <div>
                        <svg viewBox="0 0 600 150" style={{ width: '100%', height: 150, display: 'block' }}>
                          <line x1="10" y1={thrY} x2="590" y2={thrY} stroke="#ff3b30" strokeDasharray="4 4" strokeWidth="1.2" />
                          <text x="14" y={Math.max(12, thrY - 4)} fill="#ff3b30" fontSize="11">
                            Охрана ({thr} dB)
                          </text>
                          <polyline fill="none" stroke="#0071e3" strokeWidth="2" points={poly} />
                        </svg>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, color: '#86868b', marginTop: 4 }}>
                          <span>Мин: {minSeen.toFixed(1)} dBFS</span>
                          <span>Точек за 24ч: {pts.length}</span>
                          <span>Макс: {maxSeen.toFixed(1)} dBFS</span>
                        </div>
                      </div>
                    )
                  })()}
                </Panel>

                <Panel
                  title={lang === 'RU' ? 'Живая лента диалогов и задержек' : 'Live Voice Feed & Latency'}
                  icon={Activity}
                  action={<span style={{ fontSize: 12.5, color: '#86868b' }}>{(analytics?.events ?? []).length} · live · 4s</span>}
                >
                  {(analytics?.events ?? []).length === 0 ? (
                    <p style={{ color: '#86868b', fontSize: 13.5, margin: 0 }}>
                      {lang === 'RU' ? 'Пока нет зафиксированных голосовых запросов.' : 'No voice events recorded yet.'}
                    </p>
                  ) : (
                    <>
                      <div style={{ marginBottom: 8 }}>
                        <input
                          type="text"
                          placeholder={lang === 'RU' ? 'Фильтр по тексту или имени...' : 'Filter by transcript or speaker...'}
                          value={eventsQuery}
                          onChange={(e) => setEventsQuery(e.target.value)}
                          style={{
                            width: '100%',
                            padding: '7px 10px',
                            borderRadius: 9,
                            border: '1px solid rgba(0,0,0,0.1)',
                            fontSize: 13,
                          }}
                        />
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 540, overflowY: 'auto' }}>
                        {(analytics?.events ?? [])
                          .filter((ev) => {
                            const q = eventsQuery.trim().toLowerCase()
                            if (!q) return true
                            return (
                              ev.transcript.toLowerCase().includes(q) ||
                              (ev.speaker_name || '').toLowerCase().includes(q) ||
                              ev.route.toLowerCase().includes(q)
                            )
                          })
                          .map((ev) => (
                        <div
                          key={ev.id}
                          style={{
                            padding: '9px 12px',
                            borderRadius: 10,
                            background: 'rgba(0,0,0,0.03)',
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                          }}
                        >
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12.5 }}>
                            <span style={{ color: '#6e6e73', fontWeight: 500 }}>
                              {formatTurnTime(ev.ts, lang)} ·{' '}
                              <strong style={{ color: ev.speaker_role === 'guest' ? '#ff9500' : '#0071e3' }}>
                                {ev.speaker_name || (lang === 'RU' ? 'Не распознан' : 'Unknown')}
                              </strong>
                              {ev.speaker_score !== null ? ` (${Math.round(ev.speaker_score * 100)}%)` : ''}
                            </span>
                            <span style={{ color: '#86868b' }}>
                              {ev.route} · Brain {ev.brain_ms}ms{ev.llm_ms > 0 ? ` · LLM ${ev.llm_ms}ms` : ''}
                              {ev.total_ms > 0 ? ` · Σ ${ev.total_ms}ms` : ''}
                            </span>
                          </div>
                          <div style={{ fontSize: 14, color: '#1d1d1f' }}>{ev.transcript}</div>
                          <div style={{ fontSize: 12, color: '#86868b' }}>
                            {ev.rms_dbfs !== null ? `RMS: ${ev.rms_dbfs} dBFS` : 'RMS: —'}
                            {ev.wake_cutoff !== null ? ` · Wake порог: ${ev.wake_cutoff}%` : ''}
                          </div>
                        </div>
                      ))}
                      </div>
                    </>
                  )}
                </Panel>
              </div>
            </>
          )}

          {view === 'settings' && (
            <>
              <div className="page-heading subpage-heading">
                <div>
                  <div className="eyebrow">
                    <span className="heading-line" />
                    {lang === 'RU' ? 'КОНФИГУРАЦИЯ И ОНБОРДИНГ' : 'PERSONALIZE YOUR ASSISTANT'}
                  </div>
                  <h1>{t.settingsTitle}</h1>
                  <p>{t.settingsSub}</p>
                </div>
                <button className="save-button" onClick={() => void handleSaveSettings()}>
                  <Check size={15} />
                  {t.save}
                </button>
              </div>

              {wizard && (
                <section className="wizard">
                  <div className="wizard-intro">
                    <div className="wizard-icon">
                      <Sparkles size={17} />
                    </div>
                    <div>
                      <strong>{t.wizard}</strong>
                      <p>
                        {lang === 'RU'
                          ? 'Пройдите шаги по очереди, чтобы подключить дом, нейросеть, голос и колонку.'
                          : "Let's get your assistant ready, one step at a time."}
                      </p>
                    </div>
                    <button
                      className="wizard-dismiss"
                      onClick={() => {
                        setWizard(false)
                        void saveSettings({ wizard_dismissed: true })
                      }}
                      aria-label="Скрыть мастер"
                    >
                      <X size={16} />
                    </button>
                  </div>
                  <div className="wizard-steps">
                    {[t.security, t.home, t.ai, t.voice, t.flash].map((item, i) => (
                      <button
                        key={item}
                        className={`wizard-step ${step === i ? 'current' : step > i ? 'completed' : ''}`}
                        onClick={() => setStep(i)}
                      >
                        <span>{step > i ? <Check size={13} /> : `0${i + 1}`}</span>
                        {item}
                        {i < 4 && <i />}
                      </button>
                    ))}
                  </div>
                  <div className="wizard-footer">
                    <span>
                      {lang === 'RU' ? `Шаг ${step + 1} из 5` : `Step ${step + 1} of 5`} <b>·</b>{' '}
                      {lang === 'RU' ? 'Все ключи хранятся локально в SQLite' : 'All credentials stay local in SQLite'}
                    </span>
                    <button onClick={() => (step === 4 ? setView('flasher') : setStep(step + 1))}>
                      {t.continue}
                      <ChevronRight size={14} />
                    </button>
                  </div>
                </section>
              )}

              <div className="settings-layout">
                <aside className="settings-nav">
                  {(
                    [
                      ['security', Shield, t.security],
                      ['homeassistant', Activity, t.home],
                      ['ai', Brain, t.ai],
                      ['voice', Mic2, t.voice],
                      ['flash', Radio, t.flash],
                      ['servers', HardDrive, lang === 'RU' ? 'Серверы (SSH)' : 'SSH Servers'],
                      ['vision', Camera, lang === 'RU' ? 'Камера и зрение' : 'Camera & Vision'],
                    ] as const
                  ).map(([id, Icon, label], i) => (
                    <button key={id} className={step === i ? 'selected' : ''} onClick={() => setStep(i)}>
                      <Icon size={15} />
                      {label}
                    </button>
                  ))}
                </aside>

                <div className="settings-main">
                  {step === 0 && (
                    <Panel title={lang === 'RU' ? 'Безопасность и профиль' : 'Security & personalization'} icon={Shield}>
                      <div className="settings-fields">
                        <Field
                          label={lang === 'RU' ? 'PIN-код доступа к панели (опционально)' : 'Admin PIN lock (optional)'}
                          placeholder={settings.has_admin_pin ? String(settings.admin_pin_masked || '••••') : 'Оставьте пустым без блокировки'}
                          value={String(settings.admin_pin || '')}
                          onChange={(v) => updateSetting('admin_pin', v)}
                          secret
                        />
                        <Field
                          label={lang === 'RU' ? 'Имя пользователя' : 'Preferred name'}
                          value={String(settings.user_name || '')}
                          onChange={(v) => updateSetting('user_name', v)}
                        />
                        <Field
                          label={lang === 'RU' ? 'Обращение (напр. сэр)' : 'Honorific'}
                          value={String(settings.honorific || '')}
                          onChange={(v) => updateSetting('honorific', v)}
                        />
                        <Field
                          label={lang === 'RU' ? 'Город' : 'City'}
                          value={String(settings.city || '')}
                          onChange={(v) => updateSetting('city', v)}
                        />
                        <Field
                          label={lang === 'RU' ? 'Часовой пояс' : 'Timezone'}
                          value={String(settings.timezone || '')}
                          onChange={(v) => updateSetting('timezone', v)}
                        />
                      </div>
                      <div className="settings-footer">
                        <span>
                          {settings.has_admin_pin
                            ? lang === 'RU'
                              ? 'PIN-код включён (оставьте пустым, чтобы не менять)'
                              : 'PIN lock is active'
                            : lang === 'RU'
                              ? 'Блокировка PIN-кодом сейчас выключена'
                              : 'Local PIN lock is currently off'}
                        </span>
                        <button className="outline-button" onClick={() => void handleSaveSettings()}>
                          <Check size={13} /> {t.save}
                        </button>
                      </div>
                    </Panel>
                  )}

                  {step === 1 && (
                    <Panel title={lang === 'RU' ? 'Интеграция с Home Assistant' : 'Home Assistant integration'} icon={Activity}>
                      <div className="settings-fields">
                        <Field
                          label="Home Assistant URL"
                          value={String(settings.ha_url || '')}
                          onChange={(v) => updateSetting('ha_url', v)}
                        />
                        <Field
                          label="Long-Lived Access Token"
                          placeholder={settings.has_ha_token ? String(settings.ha_token_masked || '••••') : 'Вставьте токен из профиля HA'}
                          value={String(settings.ha_token || '')}
                          onChange={(v) => updateSetting('ha_token', v)}
                          secret
                        />
                      </div>
                      <button className="connect-button" onClick={() => void handleTestHa()}>
                        <Activity size={14} />
                        {lang === 'RU' ? 'Проверить и загрузить сущности HA' : `${t.test} & Sync entities`}
                      </button>
                      {haStatusMsg && <p className="panel-lede">{haStatusMsg}</p>}
                      <div className="entity-heading">
                        {lang === 'RU' ? 'НАЗНАЧЕННЫЕ СУЩНОСТИ' : 'ASSIGNED ENTITIES'}{' '}
                        {haEntities && (
                          <span className="synced-tag">
                            <Check size={11} /> SYNCED
                          </span>
                        )}
                      </div>
                      <div className="settings-fields">
                        {(
                          [
                            ['ha_satellite', lang === 'RU' ? 'Голосовой спутник' : 'Voice satellite', haEntities?.satellites],
                            ['ha_weather', lang === 'RU' ? 'Погода' : 'Weather entity', haEntities?.weathers],
                            ['ha_person', lang === 'RU' ? 'Трекер персоны' : 'Person tracker', haEntities?.persons],
                            ['ha_todo', lang === 'RU' ? 'Список покупок (todo)' : 'Shopping list', haEntities?.todos],
                            ['ha_tv', lang === 'RU' ? 'ТВ (анти-ложные срабатывания)' : 'TV switch', haEntities?.devices],
                            ['ha_climate', lang === 'RU' ? 'Климат / Кондиционер' : 'Climate entity', haEntities?.devices],
                            ['ha_vacuum', lang === 'RU' ? 'Пылесос' : 'Vacuum entity', haEntities?.devices],
                          ] as const
                        ).map(([key, label, options]) => (
                          <label className="field" key={key}>
                            <span>{label}</span>
                            {options && options.length > 0 ? (
                              <select value={String(settings[key] || '')} onChange={(e) => updateSetting(key, e.target.value)}>
                                <option value="">{lang === 'RU' ? 'Не выбрано' : 'Not assigned'}</option>
                                {options.map((opt) => (
                                  <option key={opt.entity_id} value={opt.entity_id}>
                                    {opt.name} ({opt.entity_id})
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <input
                                value={String(settings[key] || '')}
                                onChange={(e) => updateSetting(key, e.target.value)}
                                placeholder="entity_id"
                              />
                            )}
                          </label>
                        ))}
                      </div>
                      <div className="settings-fields" style={{ marginTop: 12 }}>
                        <Field
                          label={lang === 'RU' ? 'Белый список оффлайн-устройств (через запятую)' : 'Offline ignore whitelist (comma-separated)'}
                          placeholder="wled, update., _favorite_current_song"
                          value={String(settings.ha_offline_ignore || '')}
                          onChange={(v) => updateSetting('ha_offline_ignore', v)}
                        />
                      </div>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 10 }}>
                        <button
                          type="button"
                          className="outline-button"
                          disabled={haInspectBusy}
                          onClick={() => {
                            setHaInspectBusy(true)
                            void getHaInspection()
                              .then((res) => setHaInspectRes(res))
                              .finally(() => setHaInspectBusy(false))
                          }}
                        >
                          {haInspectBusy ? <LoaderCircle size={13} className="spin" /> : <Shield size={13} />}
                          {lang === 'RU' ? 'Техосмотр HA' : 'HA Tech Inspection'}
                        </button>
                        <button
                          type="button"
                          className="outline-button"
                          disabled={haClimateBusy}
                          onClick={() => {
                            setHaClimateBusy(true)
                            void getHaClimate(48)
                              .then((res) => setHaClimateRes(res))
                              .finally(() => setHaClimateBusy(false))
                          }}
                        >
                          {haClimateBusy ? <LoaderCircle size={13} className="spin" /> : <Gauge size={13} />}
                          {lang === 'RU' ? 'Тренды климата (48ч)' : 'Climate Trends (48h)'}
                        </button>
                      </div>
                      {haInspectRes && (
                        <div style={{ marginTop: 12, padding: '10px 12px', borderRadius: 10, background: 'rgba(0,0,0,0.03)', fontSize: 13 }}>
                          <div style={{ fontWeight: 600, marginBottom: 6 }}>{haInspectRes.spoken_summary}</div>
                          {haInspectRes.broken_refs?.length > 0 && (
                            <div style={{ marginBottom: 6, color: '#d70015' }}>
                              {lang === 'RU' ? 'Битые ссылки:' : 'Broken refs:'}{' '}
                              {haInspectRes.broken_refs.slice(0, 5).map((b) => `${b.source_title} -> ${b.entity_id}`).join('; ')}
                            </div>
                          )}
                          {haInspectRes.offline_entities?.length > 0 && (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                              <span style={{ color: '#86868b', fontSize: 12 }}>
                                {lang === 'RU' ? 'Недоступные сущности:' : 'Offline entities:'}
                              </span>
                              {haInspectRes.offline_entities.slice(0, 6).map((oe) => (
                                <div key={oe.entity_id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                                  <span>{oe.name} ({oe.entity_id})</span>
                                  <button
                                    type="button"
                                    className="outline-button"
                                    style={{ padding: '2px 8px', fontSize: 11.5 }}
                                    onClick={() =>
                                      void updateHaIgnore({ pattern: oe.entity_id, action: 'add' }).then((r) => {
                                        updateSetting('ha_offline_ignore', (r.patterns || []).join(', '))
                                        void getHaInspection().then(setHaInspectRes)
                                      })
                                    }
                                  >
                                    {lang === 'RU' ? 'Игнорировать' : 'Ignore'}
                                  </button>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                      {haClimateRes && (
                        <div style={{ marginTop: 10, padding: '10px 12px', borderRadius: 10, background: 'rgba(10,132,255,0.06)', fontSize: 13 }}>
                          <div>{haClimateRes.speech}</div>
                          {haClimateRes.suggestion?.rule_text && (
                            <button
                              type="button"
                              className="outline-button"
                              style={{ marginTop: 8, padding: '4px 10px', fontSize: 12 }}
                              onClick={() =>
                                void createRoutine(haClimateRes.suggestion!.rule_text).then((r) => {
                                  if (r.routines) setState((prev) => ({ ...prev, routines: r.routines }))
                                  notify(r.speech || (lang === 'RU' ? 'Правило создано' : 'Rule created'))
                                })
                              }
                            >
                              <Plus size={12} /> {lang === 'RU' ? 'Создать предложенное правило' : 'Create suggested rule'}
                            </button>
                          )}
                        </div>
                      )}
                    </Panel>
                  )}

                  {step === 2 && (
                    <>
                      <Panel title={lang === 'RU' ? 'Искусственный интеллект (LLM)' : 'AI & language model'} icon={Brain}>
                        <div className="locked-note" style={{ marginBottom: 14 }}>
                          <Sparkles size={13} />{' '}
                          {lang === 'RU'
                            ? 'Активный каскад: 1. Gemini (через прокси) → 2. DeepSeek (напрямую) → 3. Локально (Ollama jarvis-qwen3b)'
                            : 'Active cascade: 1. Gemini (proxy) → 2. DeepSeek (direct) → 3. Local (Ollama jarvis-qwen3b)'}
                        </div>
                        <div className="provider-grid">
                          {(
                            [
                              ['gemini', 'Google Gemini', '✳', 'gemini-3.5-flash-lite'],
                              ['deepseek', 'DeepSeek', '✦', 'deepseek-chat'],
                              ['anthropic', 'Anthropic Claude', '◈', 'claude-3-5-haiku-latest'],
                              ['openai', 'OpenAI / GPT', '◎', 'gpt-4o-mini'],
                              ['openrouter', 'OpenRouter', '⌘', 'google/gemini-2.0-flash-001'],
                              ['ollama', 'Local Ollama', '◌', 'jarvis-qwen3b:latest'],
                              ['custom', 'Custom OpenAI URL', '↗', 'gpt-4o-mini'],
                            ] as const
                          ).map(([pid, pname, sym, defModel]) => (
                            <button
                              type="button"
                              key={pid}
                              className={`provider-card ${settings.llm_provider === pid ? 'provider-active' : ''}`}
                              onClick={() => {
                                updateSetting('llm_provider', pid)
                                updateSetting('llm_model', defModel)
                              }}
                            >
                              <span className="provider-symbol">{sym}</span>
                              <span>{pname}</span>
                              {settings.llm_provider === pid && <Check size={13} />}
                            </button>
                          ))}
                        </div>
                        <div className="settings-fields">
                          <Field
                            label={lang === 'RU' ? 'API Key (Gemini / Основной)' : 'Primary API Key'}
                            placeholder={settings.has_llm_api_key ? String(settings.llm_api_key_masked || '••••') : 'Введите API-ключ'}
                            value={String(settings.llm_api_key || '')}
                            onChange={(v) => updateSetting('llm_api_key', v)}
                            secret
                          />
                          <Field
                            label={lang === 'RU' ? 'DeepSeek API Key (Резерв №2)' : 'DeepSeek API Key (Tier 2)'}
                            placeholder={settings.has_deepseek_api_key ? String(settings.deepseek_api_key_masked || '••••') : 'sk-...'}
                            value={String(settings.deepseek_api_key || '')}
                            onChange={(v) => updateSetting('deepseek_api_key', v)}
                            secret
                          />
                          <Field
                            label={lang === 'RU' ? 'Основная модель' : 'Primary model'}
                            value={String(settings.llm_model || '')}
                            onChange={(v) => updateSetting('llm_model', v)}
                          />
                          <Field
                            label={lang === 'RU' ? 'Цепочка резерва (Fallback)' : 'Fallback chain'}
                            value={String(settings.llm_fallback || '')}
                            onChange={(v) => updateSetting('llm_fallback', v)}
                          />
                          <label className="field">
                            <span>{lang === 'RU' ? 'Характер / Промпт' : 'Persona / System prompt'}</span>
                            <select value={String(settings.llm_persona || 'classic')} onChange={(e) => updateSetting('llm_persona', e.target.value)}>
                              <option value="classic">Классический Джарвис</option>
                              <option value="concise">Краткий ассистент</option>
                              <option value="custom">Свой системный промпт</option>
                            </select>
                          </label>
                          {(settings.llm_provider === 'ollama' || settings.llm_provider === 'custom') && (
                            <Field
                              label="Base URL"
                              placeholder="http://127.0.0.1:11434"
                              value={String(settings.llm_base_url || '')}
                              onChange={(v) => updateSetting('llm_base_url', v)}
                            />
                          )}
                        </div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10, marginTop: 13 }}>
                          <button className="outline-button" onClick={() => void handleTestLlm()} disabled={testingLlm}>
                            {testingLlm ? <LoaderCircle size={13} className="spin" /> : <Sparkles size={13} />}
                            {lang === 'RU' ? 'Проверить основной' : 'Test primary'}
                          </button>
                          <button
                            className="outline-button"
                            disabled={testingLlm}
                            onClick={() => {
                              setTestingLlm(true)
                              void testLlmConnection({
                                ...settings,
                                llm_provider: 'deepseek',
                                llm_model: 'deepseek-chat',
                                route_llm: false,
                              } as Record<string, unknown>)
                                .then((res) => {
                                  const msg = res.ok ? `DeepSeek: ${res.latency_ms} мс · «${res.reply}»` : `DeepSeek: ${res.error || 'ошибка'}`
                                  setLlmStatusMsg(msg)
                                  notify(msg)
                                })
                                .catch((e) => {
                                  const msg = e instanceof Error ? e.message : 'Ошибка DeepSeek'
                                  setLlmStatusMsg(msg)
                                  notify(msg)
                                })
                                .finally(() => setTestingLlm(false))
                            }}
                          >
                            {testingLlm ? <LoaderCircle size={13} className="spin" /> : <Zap size={13} />}
                            {lang === 'RU' ? 'Проверить DeepSeek' : 'Test DeepSeek'}
                          </button>
                          {llmStatusMsg && <span style={{ fontSize: 13.5, color: '#6e6e73' }}>{llmStatusMsg}</span>}
                        </div>
                      </Panel>

                      <Panel title={lang === 'RU' ? 'Сеть и VLESS-прокси (опционально)' : 'Network & VLESS proxy'} icon={Network}>
                        <div className="radio-cards">
                          {(
                            [
                              ['direct', lang === 'RU' ? 'Прямое подключение' : 'Direct connection', lang === 'RU' ? 'Без прокси' : 'Fastest direct route'],
                              ['vless', lang === 'RU' ? 'Встроенный VLESS' : 'Built-in VLESS', lang === 'RU' ? 'Ссылка vless://...' : 'Encrypted VLESS link'],
                              ['external', lang === 'RU' ? 'Внешний HTTP / SOCKS5' : 'External HTTP / SOCKS5', lang === 'RU' ? 'Локальный Xray (10809)' : 'Existing proxy server'],
                            ] as const
                          ).map(([mode, titleTxt, subTxt]) => (
                            <label key={mode}>
                              <input
                                type="radio"
                                name="proxy_mode"
                                checked={settings.proxy_mode === mode}
                                onChange={() => updateSetting('proxy_mode', mode)}
                              />
                              <span>
                                <strong>{titleTxt}</strong>
                                <small>{subTxt}</small>
                              </span>
                            </label>
                          ))}
                        </div>
                        <div className="settings-fields">
                          <Field
                            label="VLESS URI"
                            placeholder={settings.has_vless_uri ? String(settings.vless_uri_masked || 'vless://••••') : 'vless://...'}
                            value={String(settings.vless_uri || '')}
                            onChange={(v) => updateSetting('vless_uri', v)}
                            secret
                          />
                          <Field
                            label={lang === 'RU' ? 'URL прокси (HTTP / SOCKS5)' : 'External proxy URL'}
                            value={String(settings.proxy_url || '')}
                            onChange={(v) => updateSetting('proxy_url', v)}
                          />
                        </div>
                        <div className="route-options">
                          <label>
                            <input
                              type="checkbox"
                              checked={Boolean(settings.route_llm)}
                              onChange={(e) => updateSetting('route_llm', e.target.checked)}
                            />
                            {lang === 'RU' ? 'Пускать LLM API через прокси' : 'Route LLM API via proxy'}
                          </label>
                          <label>
                            <input
                              type="checkbox"
                              checked={Boolean(settings.route_tg)}
                              onChange={(e) => updateSetting('route_tg', e.target.checked)}
                            />
                            {lang === 'RU' ? 'Пускать Telegram через прокси' : 'Route Telegram via proxy'}
                          </label>
                          <label>
                            <input
                              type="checkbox"
                              checked={Boolean(settings.route_search)}
                              onChange={(e) => updateSetting('route_search', e.target.checked)}
                            />
                            {lang === 'RU' ? 'Пускать веб-поиск через прокси' : 'Route web search via proxy'}
                          </label>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginTop: 12 }}>
                          <button className="outline-button" onClick={() => void handleTestProxy()} disabled={testingProxy}>
                            {testingProxy ? <LoaderCircle size={13} className="spin" /> : <Network size={13} />}
                            {lang === 'RU' ? 'Проверить прокси' : 'Test proxy'}
                          </button>
                          {proxyStatusMsg && <span style={{ fontSize: 13.5, color: '#6e6e73' }}>{proxyStatusMsg}</span>}
                        </div>
                        <div className="locked-note">
                          <LockKeyhole size={13} />{' '}
                          {lang === 'RU'
                            ? 'Локальная сеть, Home Assistant, Ollama и колонка всегда работают напрямую'
                            : 'Local LAN, Home Assistant & Ollama always connect directly'}
                        </div>
                      </Panel>
                    </>
                  )}

                  {step === 3 && (
                    <>
                      <Panel title={lang === 'RU' ? 'Речевой движок (STT и TTS)' : 'Voice engine'} icon={Mic2}>
                        <div className="settings-fields">
                          <label className="field">
                            <span>{lang === 'RU' ? 'Распознавание речи (STT)' : 'Speech-to-text'}</span>
                            <select value={String(settings.stt_engine || 'gigaam')} onChange={(e) => updateSetting('stt_engine', e.target.value)}>
                              <option value="gigaam">Локальный GigaAM (10305)</option>
                              <option value="faster_whisper">Faster-Whisper</option>
                              <option value="cloud_whisper">Облачный OpenAI / Groq Whisper</option>
                            </select>
                          </label>
                          <label className="field">
                            <span>{lang === 'RU' ? 'Язык распознавания' : 'Recognition language'}</span>
                            <select value={String(settings.stt_lang || 'ru')} onChange={(e) => updateSetting('stt_lang', e.target.value)}>
                              <option value="ru">Русский</option>
                              <option value="en">English</option>
                              <option value="auto">Авто</option>
                            </select>
                          </label>
                          <label className="field">
                            <span>{lang === 'RU' ? 'Синтез речи (TTS)' : 'Text-to-speech'}</span>
                            <select value={String(settings.tts_engine || 'piper')} onChange={(e) => updateSetting('tts_engine', e.target.value)}>
                              <option value="piper">Локальный Piper + DSP</option>
                              <option value="f5">F5-TTS</option>
                              <option value="openai">OpenAI TTS</option>
                              <option value="elevenlabs">ElevenLabs</option>
                            </select>
                          </label>
                          <label className="field">
                            <span>{lang === 'RU' ? 'Голос' : 'Voice'}</span>
                            <select value={String(settings.tts_voice || 'baranov')} onChange={(e) => updateSetting('tts_voice', e.target.value)}>
                              <option value="baranov">Баранов · Piper JARVIS</option>
                              <option value="jarvis">Jarvis Default</option>
                            </select>
                          </label>
                          <label className="field">
                            <span>
                              {lang === 'RU' ? 'Скорость речи' : 'Speech speed'} ({String(settings.tts_speed || 100)}%)
                            </span>
                            <input
                              type="range"
                              min="70"
                              max="130"
                              value={Number(settings.tts_speed || 100)}
                              onChange={(e) => updateSetting('tts_speed', Number(e.target.value))}
                            />
                          </label>
                          <label className="field">
                            <span>{lang === 'RU' ? 'Обработка звука (DSP)' : 'DSP preset'}</span>
                            <select value={String(settings.tts_dsp || 'jarvis_studio')} onChange={(e) => updateSetting('tts_dsp', e.target.value)}>
                              <option value="jarvis_studio">Jarvis Studio (компрессор + тепло)</option>
                              <option value="natural">Натуральный (без эффектов)</option>
                            </select>
                          </label>
                        </div>
                        <button className="outline-button test-prompt" onClick={() => void handlePlayTtsPreview()} disabled={playingTts}>
                          {playingTts ? <LoaderCircle size={14} className="spin" /> : <Volume2 size={14} />}
                          {playingTts
                            ? lang === 'RU'
                              ? 'Синтез и воспроизведение…'
                              : 'Playing…'
                            : lang === 'RU'
                              ? 'Прослушать реальный голос Джарвиса'
                              : 'Play live voice preview'}
                        </button>
                      </Panel>

                      <Panel title={lang === 'RU' ? 'Telegram-бот и веб-поиск' : 'Notifications & web search'} icon={Send}>
                        <div className="settings-fields">
                          <Field
                            label="Telegram Bot Token"
                            placeholder={settings.has_tg_bot_token ? String(settings.tg_bot_token_masked || '••••') : '9024849252:AA...'}
                            value={String(settings.tg_bot_token || '')}
                            onChange={(v) => updateSetting('tg_bot_token', v)}
                            secret
                          />
                          <Field
                            label="Telegram Chat ID"
                            value={String(settings.tg_chat_id || '')}
                            onChange={(v) => updateSetting('tg_chat_id', v)}
                          />
                        </div>
                        <button className="text-action detect-button" onClick={() => void handleDetectTelegram()}>
                          {lang === 'RU' ? 'Определить Chat ID по /start' : 'Auto-detect via /start'} <ChevronRight size={14} />
                        </button>
                        <div className="settings-fields search-engine">
                          <Field
                            label="SearXNG URL"
                            value={String(settings.searxng_url || '')}
                            onChange={(v) => updateSetting('searxng_url', v)}
                          />
                          <Field
                            label="Tavily / Serper API Key"
                            placeholder={settings.has_search_api_key ? String(settings.search_api_key_masked || '••••') : 'Опционально'}
                            value={String(settings.search_api_key || '')}
                            onChange={(v) => updateSetting('search_api_key', v)}
                            secret
                          />
                        </div>
                      </Panel>
                    </>
                  )}

                  {step === 4 && (
                    <Panel title={lang === 'RU' ? 'Прошивка колонки по USB' : 'Speaker provisioning'} icon={Speaker}>
                      <p className="panel-lede">
                        {lang === 'RU'
                          ? 'Задайте параметры сети для спутника и перейдите на экран прошивки ESP32.'
                          : 'Configure your voice satellite and open the hardware flasher.'}
                      </p>
                      <div className="settings-fields">
                        <Field
                          label="Wi-Fi SSID"
                          placeholder="2.4 ГГц сеть"
                          value={String(settings.wifi_ssid || '')}
                          onChange={(v) => updateSetting('wifi_ssid', v)}
                        />
                        <Field
                          label={lang === 'RU' ? 'Пароль Wi-Fi' : 'Wi-Fi password'}
                          placeholder={settings.has_wifi_password ? '••••' : 'Введите пароль'}
                          value={String(settings.wifi_password || '')}
                          onChange={(v) => updateSetting('wifi_password', v)}
                          secret
                        />
                        <Field
                          label={lang === 'RU' ? 'IP сервера Джарвиса' : 'J.A.R.V.I.S. host IP'}
                          value={String(settings.jarvis_host || '')}
                          onChange={(v) => updateSetting('jarvis_host', v)}
                        />
                      </div>
                      <button className="connect-button" onClick={() => setView('flasher')}>
                        <Radio size={14} />
                        {lang === 'RU' ? 'Открыть прошивальщик колонки' : 'Open speaker flasher'}
                      </button>
                    </Panel>
                  )}

                  {step === 5 && (
                    <>
                      <Panel title={lang === 'RU' ? 'Добавить удалённый сервер (SSH)' : 'Add remote SSH server'} icon={HardDrive}>
                        <p className="panel-lede">
                          {lang === 'RU'
                            ? 'Джарвис сможет заходить по SSH (только чтение) и проверять нагрузку, диски, systemd и Docker по фразе «сходи посмотри что с сервером ...».'
                            : 'Allow J.A.R.V.I.S. to inspect disk, memory, systemd, and Docker status via read-only SSH.'}
                        </p>
                        <div className="settings-fields">
                          <Field
                            label={lang === 'RU' ? 'Имя / псевдоним (напр. prod или nas)' : 'Server alias'}
                            placeholder="prod"
                            value={srvName}
                            onChange={setSrvName}
                          />
                          <Field label="IP / Host" placeholder="192.168.1.50" value={srvHost} onChange={setSrvHost} />
                          <Field label={lang === 'RU' ? 'SSH порт' : 'SSH port'} value={srvPort} onChange={setSrvPort} />
                          <Field label={lang === 'RU' ? 'Логин' : 'Username'} value={srvUser} onChange={setSrvUser} />
                          <Field
                            label={lang === 'RU' ? 'Пароль SSH' : 'SSH Password'}
                            placeholder="••••"
                            value={srvSecret}
                            onChange={setSrvSecret}
                            secret
                          />
                        </div>
                        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                          <button
                            className="connect-button"
                            onClick={() => {
                              if (!srvHost.trim()) {
                                notify(lang === 'RU' ? 'Укажите IP или хост' : 'Host is required')
                                return
                              }
                              void saveManagedServer({
                                name: srvName.trim() || srvHost.trim(),
                                host: srvHost.trim(),
                                port: Number(srvPort) || 22,
                                username: srvUser.trim() || 'root',
                                secret: srvSecret,
                              }).then(async (res) => {
                                if (res.ok) {
                                  setSrvName('')
                                  setSrvHost('')
                                  setSrvSecret('')
                                  notify(lang === 'RU' ? 'Сервер сохранён (пароль зашифрован)' : 'Server saved')
                                  await loadAll(true)
                                } else {
                                  notify(res.error || 'Ошибка сохранения')
                                }
                              })
                            }}
                          >
                            <Plus size={14} /> {lang === 'RU' ? 'Сохранить сервер' : 'Save server'}
                          </button>
                          <button
                            className="outline-button"
                            disabled={checkingSrvId === -1}
                            onClick={() => {
                              if (!srvHost.trim()) {
                                notify(lang === 'RU' ? 'Укажите IP или хост' : 'Host is required')
                                return
                              }
                              setCheckingSrvId(-1)
                              void testManagedServer({
                                name: srvName.trim() || srvHost.trim(),
                                host: srvHost.trim(),
                                port: Number(srvPort) || 22,
                                username: srvUser.trim() || 'root',
                                secret: srvSecret,
                              })
                                .then((r) => {
                                  setSrvReport(r.detailed_report || r.spoken_summary || r.error || '')
                                  notify(r.spoken_summary || r.error || (r.ok ? 'Подключение успешно' : 'Ошибка подключения'))
                                })
                                .catch(() => notify(lang === 'RU' ? 'Ошибка проверки подключения' : 'Connection test failed'))
                                .finally(() => setCheckingSrvId(null))
                            }}
                          >
                            {checkingSrvId === -1 ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}
                            {lang === 'RU' ? 'Проверить подключение' : 'Test connection'}
                          </button>
                        </div>
                      </Panel>

                      <Panel title={lang === 'RU' ? 'Сохранённые серверы' : 'Managed servers'} icon={Database}>
                        {servers.length === 0 ? (
                          <p style={{ color: '#86868b', fontSize: 13.5, margin: 0 }}>
                            {lang === 'RU'
                              ? 'Пока нет добавленных серверов. Добавьте здесь или напишите боту в Telegram.'
                              : 'No servers saved yet.'}
                          </p>
                        ) : (
                          <div className="reminder-list">
                            {servers.map((srv) => (
                              <div className="reminder-row" key={srv.id}>
                                <span className={`reminder-icon ${srv.last_status === 'warn' ? 'reminder-1' : ''}`}>
                                  <HardDrive size={15} />
                                </span>
                                <div className="reminder-copy">
                                  <strong>
                                    {srv.name} ({srv.username}@{srv.host}:{srv.port})
                                  </strong>
                                  <small>{srv.last_summary || (lang === 'RU' ? 'Ещё не проверялся' : 'Not checked yet')}</small>
                                </div>
                                <button
                                  className="outline-button"
                                  disabled={checkingSrvId === srv.id}
                                  onClick={() => {
                                    setCheckingSrvId(srv.id)
                                    void checkManagedServer(srv.id)
                                      .then((r) => {
                                        setSrvReport(r.detailed_report || r.spoken_summary)
                                        if (r.servers) setServers(r.servers)
                                        notify(r.spoken_summary)
                                      })
                                      .finally(() => setCheckingSrvId(null))
                                  }}
                                >
                                  {checkingSrvId === srv.id ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}
                                  {lang === 'RU' ? 'Проверить' : 'Check'}
                                </button>
                                <button
                                  className="remove-skill"
                                  aria-label="Удалить сервер"
                                  onClick={() => void deleteManagedServer(srv.id).then(() => loadAll(true))}
                                >
                                  <Trash2 size={14} />
                                </button>
                              </div>
                            ))}
                          </div>
                        )}
                        {srvReport && (
                          <pre
                            className="console-log"
                            style={{ marginTop: 14, height: 'auto', maxHeight: 240, whiteSpace: 'pre-wrap', fontSize: 12, color: '#e5e5ea' }}
                          >
                            {srvReport}
                          </pre>
                        )}
                      </Panel>
                    </>
                  )}

                  {step === 6 && (
                    <>
                      <Panel
                        title={lang === 'RU' ? 'Камера и машинное зрение (Frigate)' : 'Camera & Vision (Frigate)'}
                        icon={Camera}
                        action={
                          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                            <button
                              type="button"
                              className={visionStreamMode === 'live' ? 'primary-button' : 'outline-button'}
                              style={{ padding: '5px 10px', fontSize: 12 }}
                              onClick={() => setVisionStreamMode('live')}
                            >
                              {lang === 'RU' ? 'Live (WebRTC)' : 'Live (WebRTC)'}
                            </button>
                            <button
                              type="button"
                              className={visionStreamMode === 'snapshot' ? 'primary-button' : 'outline-button'}
                              style={{ padding: '5px 10px', fontSize: 12 }}
                              onClick={() => {
                                setVisionStreamMode('snapshot')
                                setVisionSnapTs(Date.now())
                              }}
                            >
                              {lang === 'RU' ? 'Снимки (3с)' : 'Snapshots'}
                            </button>
                            <button
                              type="button"
                              className="outline-button"
                              onClick={() => {
                                setVisionSnapTs(Date.now())
                                void loadVisionStatus()
                              }}
                            >
                              <RefreshCw size={13} />
                              {lang === 'RU' ? 'Обновить' : 'Refresh'}
                            </button>
                            <a
                              href={`${String(settings.go2rtc_url || visionStatus?.go2rtc_url || 'http://192.168.1.142:1984').trim().replace(/\/+$/, '')}/stream.html?src=${encodeURIComponent(String(settings.frigate_camera || visionStatus?.camera || 'avtech'))}&mode=webrtc,mse,mp4,mjpeg&background=false`}
                              target="_blank"
                              rel="noreferrer"
                              className="outline-button"
                              style={{ textDecoration: 'none' }}
                            >
                              {lang === 'RU' ? 'Поток' : 'Stream'}
                            </a>
                            <a
                              href={String(settings.frigate_url || visionStatus?.frigate_url || 'http://192.168.1.142:5000')}
                              target="_blank"
                              rel="noreferrer"
                              className="outline-button"
                              style={{ textDecoration: 'none' }}
                            >
                              {lang === 'RU' ? 'Открыть Frigate' : 'Open Frigate'}
                            </a>
                          </div>
                        }
                      >
                        <p className="panel-lede">
                          {lang === 'RU'
                            ? 'Локальная детекция объектов и лиц работает на сервере 24/7, живой поток идёт локально через go2rtc (WebRTC/MSE). В облако уходит только один кадр по прямой команде (Вариант B).'
                            : 'Local Frigate detection runs 24/7 on LAN with live go2rtc WebRTC/MSE preview. Single snapshots go to Gemini only on explicit demand.'}
                        </p>

                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
                          <span className="pill" style={{ background: visionStatus?.online ? 'rgba(52,199,89,0.14)' : 'rgba(255,59,48,0.14)' }}>
                            {visionStatus?.online ? (lang === 'RU' ? 'Frigate: Онлайн' : 'Frigate: Online') : (lang === 'RU' ? 'Frigate: Нет связи' : 'Frigate: Offline')}
                          </span>
                          <span
                            className="pill"
                            style={{
                              background: visionStatus?.go2rtc_online
                                ? 'rgba(52,199,89,0.14)'
                                : visionStatus?.go2rtc_online === false
                                ? 'rgba(255,159,10,0.16)'
                                : undefined,
                            }}
                          >
                            {visionStatus?.go2rtc_online
                              ? 'go2rtc: WebRTC Live'
                              : visionStatus?.go2rtc_online === false
                              ? (lang === 'RU' ? 'go2rtc: недоступен' : 'go2rtc: offline')
                              : 'go2rtc: ...'}
                          </span>
                          <span className="pill">
                            MQTT: {visionStatus?.mqtt_connected ? (lang === 'RU' ? 'подключён' : 'connected') : (lang === 'RU' ? 'ожидание' : 'pending')}
                          </span>
                          {visionStatus?.camera_fps != null && <span className="pill">FPS: {visionStatus.camera_fps}</span>}
                          {visionStatus?.inference_ms != null && <span className="pill">OpenVINO: {visionStatus.inference_ms} мс</span>}
                          {visionStatus?.active_faces && visionStatus.active_faces.length > 0 && (
                            <span className="pill" style={{ background: 'rgba(10,132,255,0.15)' }}>
                              {lang === 'RU' ? 'Лица:' : 'Faces:'} {visionStatus.active_faces.join(', ')}
                            </span>
                          )}
                        </div>

                        <div style={{ borderRadius: 12, overflow: 'hidden', background: '#111', border: '1px solid rgba(255,255,255,0.08)', marginBottom: 14 }}>
                          {visionStreamMode === 'live' && visionStatus?.go2rtc_online !== false ? (
                            <iframe
                              key={`${String(settings.go2rtc_url || visionStatus?.go2rtc_url || 'http://192.168.1.142:1984').trim().replace(/\/+$/, '')}::${String(settings.frigate_camera || visionStatus?.camera || 'avtech')}`}
                              src={`${String(settings.go2rtc_url || visionStatus?.go2rtc_url || 'http://192.168.1.142:1984').trim().replace(/\/+$/, '')}/stream.html?src=${encodeURIComponent(String(settings.frigate_camera || visionStatus?.camera || 'avtech'))}&mode=webrtc,mse,mp4,mjpeg&background=false`}
                              title="go2rtc Live Camera"
                              allow="autoplay; fullscreen"
                              style={{ width: '100%', height: 340, border: 'none', display: 'block', background: '#111' }}
                            />
                          ) : (
                            <img
                              src={`/api/vision/snapshot.jpg?camera=${encodeURIComponent(String(settings.frigate_camera || visionStatus?.camera || 'avtech'))}&ts=${visionSnapTs}`}
                              alt="Camera preview"
                              style={{ width: '100%', maxHeight: 340, objectFit: 'contain', display: 'block' }}
                            />
                          )}
                        </div>

                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 14, alignItems: 'center', marginBottom: 14 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                            <Toggle
                              label={lang === 'RU' ? 'Облачный взгляд по команде (Вариант B)' : 'On-demand cloud vision'}
                              checked={Boolean(visionStatus ? visionStatus.cloud_vision_enabled : settings.camera_cloud_vision !== false)}
                              onChange={() => {
                                const cur = Boolean(visionStatus ? visionStatus.cloud_vision_enabled : settings.camera_cloud_vision !== false)
                                const next = !cur
                                updateSetting('camera_cloud_vision', next)
                                void inspectVision({ action: 'set_privacy', enabled: next }).then((r) => {
                                  if (r.speech) notify(r.speech)
                                  void loadVisionStatus()
                                })
                              }}
                            />
                            <span style={{ fontSize: 13.5 }}>
                              {Boolean(visionStatus ? visionStatus.cloud_vision_enabled : settings.camera_cloud_vision !== false)
                                ? (lang === 'RU' ? 'Облачный взгляд разрешён по команде' : 'Cloud look enabled on demand')
                                : (lang === 'RU' ? 'Глаза закрыты (облако заблокировано)' : 'Privacy lock (cloud blocked)')}
                            </span>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <Toggle
                              label={lang === 'RU' ? 'Автообновление кадра (3с)' : 'Auto-refresh preview'}
                              checked={visionAutoRefresh}
                              onChange={() => setVisionAutoRefresh(!visionAutoRefresh)}
                            />
                            <span style={{ fontSize: 13, color: '#86868b' }}>{lang === 'RU' ? 'Автокадр 3с' : 'Auto 3s'}</span>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <Toggle
                              label={lang === 'RU' ? 'Алерты о незнакомцах в Telegram' : 'Stranger Telegram alerts'}
                              checked={Boolean(settings.camera_stranger_alerts)}
                              onChange={() => {
                                const next = !Boolean(settings.camera_stranger_alerts)
                                updateSetting('camera_stranger_alerts', next)
                                void saveSettings({ camera_stranger_alerts: next }).then(() => {
                                  notify(
                                    next
                                      ? (lang === 'RU' ? 'Алерты о незнакомых лицах включены' : 'Stranger alerts enabled')
                                      : (lang === 'RU' ? 'Алерты о незнакомых лицах выключены' : 'Stranger alerts disabled')
                                  )
                                })
                              }}
                            />
                            <span style={{ fontSize: 13, color: '#86868b' }}>
                              {lang === 'RU' ? 'Алерт в TG на незнакомцев' : 'Stranger TG alerts'}
                            </span>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <Toggle
                              label={lang === 'RU' ? 'Алерт о забытом свете, когда дома пусто' : 'Empty home light alert'}
                              checked={settings.camera_empty_home_alert !== false}
                              onChange={() => {
                                const next = settings.camera_empty_home_alert === false
                                updateSetting('camera_empty_home_alert', next)
                                void saveSettings({ camera_empty_home_alert: next }).then(() => {
                                  notify(
                                    next
                                      ? (lang === 'RU' ? 'Контроль забытого света включён' : 'Empty home alert enabled')
                                      : (lang === 'RU' ? 'Контроль забытого света выключен' : 'Empty home alert disabled')
                                  )
                                })
                              }}
                            />
                            <span style={{ fontSize: 13, color: '#86868b' }}>
                              {lang === 'RU' ? 'Алерт о забытом свете' : 'Empty home alert'}
                            </span>
                          </div>
                        </div>

                        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
                          <input
                            type="text"
                            className="field-input"
                            style={{ flex: '1 1 220px', padding: '8px 12px', borderRadius: 10, border: '1px solid rgba(0,0,0,0.12)' }}
                            placeholder={lang === 'RU' ? 'Вопрос по кадру (напр. что лежит на столе?)…' : 'Ask about the frame…'}
                            value={visionQuestion}
                            onChange={(e) => setVisionQuestion(e.target.value)}
                          />
                          <button
                            type="button"
                            className="save-button"
                            disabled={visionBusy}
                            onClick={() => {
                              setVisionBusy(true)
                              const cam = String(settings.frigate_camera || 'avtech')
                              void inspectVision({ action: 'analyze_frame', question: visionQuestion || 'Что сейчас видно на камере?', camera: cam })
                                .then((r) => {
                                  setVisionReply(r.speech || '')
                                  setVisionSnapTs(Date.now())
                                })
                                .finally(() => setVisionBusy(false))
                            }}
                          >
                            {visionBusy ? <LoaderCircle size={14} className="spin" /> : <Eye size={14} />}
                            {lang === 'RU' ? 'Посмотреть сейчас' : 'Look now'}
                          </button>
                          <button
                            type="button"
                            className="outline-button"
                            disabled={visionBusy}
                            onClick={() => {
                              setVisionBusy(true)
                              const cam = String(settings.frigate_camera || 'avtech')
                              void inspectVision({ action: 'local_status', camera: cam })
                                .then((r) => setVisionReply(r.speech || ''))
                                .finally(() => setVisionBusy(false))
                            }}
                          >
                            {lang === 'RU' ? 'Локально (0 облака)' : 'Local status'}
                          </button>
                          <button
                            type="button"
                            className="outline-button"
                            disabled={visionBusy}
                            onClick={() => {
                              setVisionBusy(true)
                              void getVisionAbsenceDigest(12)
                                .then((r) => setVisionReply(r.speech || ''))
                                .finally(() => setVisionBusy(false))
                            }}
                          >
                            {lang === 'RU' ? 'Дайджест (12ч)' : 'Digest (12h)'}
                          </button>
                          <button
                            type="button"
                            className="outline-button"
                            disabled={visionBusy}
                            onClick={() => {
                              setVisionBusy(true)
                              const cam = String(settings.frigate_camera || 'avtech')
                              void inspectVision({ action: 'send_telegram', question: visionQuestion, camera: cam })
                                .then((r) => {
                                  if (r.speech) {
                                    setVisionReply(r.speech)
                                    notify(r.speech)
                                  }
                                })
                                .finally(() => setVisionBusy(false))
                            }}
                          >
                            <Send size={13} />
                            {lang === 'RU' ? 'В Telegram' : 'To Telegram'}
                          </button>
                        </div>

                        {visionReply && (
                          <div style={{ padding: '10px 12px', borderRadius: 10, background: 'rgba(10,132,255,0.08)', fontSize: 13.5, marginBottom: 12 }}>
                            {visionReply}
                          </div>
                        )}

                        {visionStatus?.recent_events && visionStatus.recent_events.length > 0 && (
                          <div className="reminder-list">
                            {visionStatus.recent_events.slice(0, 5).map((ev) => (
                              <div className="reminder-row" key={ev.id}>
                                <span className="reminder-icon">
                                  <Camera size={14} />
                                </span>
                                <div className="reminder-copy">
                                  <strong>{ev.face ? `${ev.label_ru} (${ev.face})` : ev.label_ru}</strong>
                                  <small>
                                    {new Date(ev.start_time * 1000).toLocaleTimeString('ru-RU')}
                                    {ev.zones?.length ? ` · зоны: ${ev.zones.join(', ')}` : ''}
                                  </small>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </Panel>

                      <Panel title={lang === 'RU' ? 'Подключение Frigate и камер' : 'Frigate & Camera Connection'} icon={Network}>
                        <div className="settings-fields">
                          <Field
                            label="Frigate URL"
                            placeholder="http://192.168.1.142:5000"
                            value={String(settings.frigate_url || 'http://192.168.1.142:5000')}
                            onChange={(v) => updateSetting('frigate_url', v)}
                          />
                          <Field
                            label="go2rtc URL"
                            placeholder="http://192.168.1.142:1984"
                            value={String(settings.go2rtc_url || 'http://192.168.1.142:1984')}
                            onChange={(v) => updateSetting('go2rtc_url', v)}
                          />
                          <Field
                            label={lang === 'RU' ? 'MQTT брокер (хост)' : 'MQTT Host'}
                            placeholder="192.168.1.142"
                            value={String(settings.mqtt_host || '192.168.1.142')}
                            onChange={(v) => updateSetting('mqtt_host', v)}
                          />
                          <Field
                            label={lang === 'RU' ? 'MQTT порт' : 'MQTT Port'}
                            type="number"
                            placeholder="1883"
                            value={String(settings.mqtt_port || 1883)}
                            onChange={(v) => updateSetting('mqtt_port', Number(v) || 1883)}
                          />
                          <Field
                            label={lang === 'RU' ? 'Камера по умолчанию' : 'Default camera'}
                            placeholder="avtech"
                            value={String(settings.frigate_camera || 'avtech')}
                            onChange={(v) => updateSetting('frigate_camera', v)}
                          />
                        </div>
                        {visionStatus?.available_cameras && visionStatus.available_cameras.length > 0 && (
                          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}>
                            {visionStatus.available_cameras.map((camName) => (
                              <button
                                key={camName}
                                type="button"
                                className="outline-button"
                                onClick={() => {
                                  updateSetting('frigate_camera', camName)
                                  setVisionSnapTs(Date.now())
                                }}
                              >
                                {camName}
                              </button>
                            ))}
                          </div>
                        )}
                        <div style={{ display: 'flex', gap: 10, marginTop: 14 }}>
                          <button className="save-button" onClick={() => void handleSaveSettings()}>
                            <Check size={14} /> {t.save}
                          </button>
                          <button
                            type="button"
                            className="outline-button"
                            onClick={() => void loadVisionStatus().then(() => notify(lang === 'RU' ? 'Статус камеры обновлён' : 'Camera status refreshed'))}
                          >
                            <RefreshCw size={13} /> {t.test}
                          </button>
                        </div>
                      </Panel>
                    </>
                  )}
                </div>
              </div>
            </>
          )}

          {view === 'flasher' && (
            <>
              <div className="page-heading subpage-heading">
                <div>
                  <div className="eyebrow">
                    <span className="heading-line" />
                    {lang === 'RU' ? 'ПРОШИВКА И ПОДКЛЮЧЕНИЕ' : 'HARDWARE PROVISIONING'}
                  </div>
                  <h1>{t.flashTitle}</h1>
                  <p>{t.flashSub}</p>
                </div>
                <button className="back-button" onClick={() => setView('dashboard')}>
                  <ChevronLeft size={14} />
                  {t.back}
                </button>
              </div>

              <div className="flasher-layout">
                <div className="flasher-main">
                  <Panel title={t.board} icon={Cpu}>
                    <div className="board-grid">
                      {(['ESP32-S3-N16R8', 'ESP32-S3-Korvo-2', 'Home Assistant Voice', 'ESP32-S3-Box-3'] as const).map((item, i) => (
                        <button key={item} className={`board-card ${board === item ? 'board-selected' : ''}`} onClick={() => setBoard(item)}>
                          <div className="board-illustration">
                            <div className={`board-graphic graphic-${i}`}>
                              <span />
                              <i />
                              <b />
                            </div>
                          </div>
                          <strong>{item}</strong>
                          <small>{['I²S mic + amp + OLED', 'Audio dev kit', 'Voice Preview Edition', 'Touchscreen speaker'][i]}</small>
                          {board === item && (
                            <span className="board-check">
                              <Check size={12} />
                            </span>
                          )}
                        </button>
                      ))}
                    </div>
                  </Panel>

                  <Panel title={lang === 'RU' ? 'Способ подключения' : 'Connection method'} icon={Network}>
                    <div className="connection-choice selected-choice">
                      <div className="connection-choice-head">
                        <span className="radio-dot" />
                        <div>
                          <strong>{lang === 'RU' ? 'Локальный COM-порт браузера · Web Serial' : 'Local browser · Web Serial'}</strong>
                          <small>
                            {lang === 'RU'
                              ? 'Прошивка напрямую из Chrome / Edge по USB-кабелю компьютера'
                              : 'Connect directly from Chrome or Edge over USB'}
                          </small>
                        </div>
                        <span className="recommended">RECOMMENDED</span>
                      </div>
                      <button className="connect-port" onClick={() => void handlePickWebSerialPort()}>
                        <Radio size={14} />
                        {serialPortLabel ? `${t.connected}: ${serialPortLabel}` : t.connect}
                        <ChevronRight size={14} />
                      </button>
                      {serialPortLabel && (
                        <div className="port-detected">
                          <span className="green-pulse" />
                          <span>Web Serial</span>
                          <span className="port-name">{serialPortLabel}</span>
                          <span className="port-connected">{t.connected}</span>
                        </div>
                      )}
                    </div>
                    <div className="server-serial">
                      <div>
                        <span>{lang === 'RU' ? 'USB-порт на сервере' : 'Server USB port'}</span>
                        <small>
                          {flashInfo.server_ports.length > 0
                            ? `${flashInfo.server_ports.length} обнаружено`
                            : lang === 'RU'
                              ? 'На сервере не обнаружено'
                              : 'No host USB serial ports'}
                        </small>
                      </div>
                      <select disabled={flashInfo.server_ports.length === 0}>
                        {flashInfo.server_ports.length > 0 ? (
                          flashInfo.server_ports.map((p) => (
                            <option key={p} value={p}>
                              {p}
                            </option>
                          ))
                        ) : (
                          <option value="">Нет USB-портов</option>
                        )}
                      </select>
                    </div>
                  </Panel>

                  <Panel title={lang === 'RU' ? 'Параметры спутника' : 'Provisioning'} icon={Wifi}>
                    <div className="settings-fields">
                      <Field
                        label="Wi-Fi SSID"
                        value={String(settings.wifi_ssid || '')}
                        onChange={(v) => updateSetting('wifi_ssid', v)}
                      />
                      <Field
                        label={lang === 'RU' ? 'Пароль Wi-Fi' : 'Wi-Fi password'}
                        placeholder={settings.has_wifi_password ? '••••' : 'Введите пароль'}
                        value={String(settings.wifi_password || '')}
                        onChange={(v) => updateSetting('wifi_password', v)}
                        secret
                      />
                      <Field
                        label={lang === 'RU' ? 'IP сервера Джарвиса' : 'J.A.R.V.I.S. host IP'}
                        value={String(settings.jarvis_host || '')}
                        onChange={(v) => updateSetting('jarvis_host', v)}
                      />
                    </div>
                    <div className="wakeword-row">
                      <label className="field">
                        <span>Wake word</span>
                        <select value={String(settings.wake_word || 'Джарвис')} onChange={(e) => updateSetting('wake_word', e.target.value)}>
                          <option value="Джарвис">Джарвис</option>
                          <option value="Hey Jarvis">Hey Jarvis</option>
                          <option value="OK Nabu">OK Nabu</option>
                        </select>
                      </label>
                      <label className="field">
                        <span>
                          {lang === 'RU' ? 'Чувствительность wake-word' : 'Sensitivity'}{' '}
                          <b>{String(settings.wake_sensitivity || 85)}%</b>
                        </span>
                        <input
                          type="range"
                          min="0"
                          max="100"
                          value={Number(settings.wake_sensitivity || 85)}
                          onChange={(e) => updateSetting('wake_sensitivity', Number(e.target.value))}
                        />
                      </label>
                    </div>
                  </Panel>
                </div>

                <aside className="flasher-side">
                  <Panel title={lang === 'RU' ? 'Прошивка' : 'Firmware flash'} icon={Zap}>
                    <div className="flash-summary">
                      <div className="flash-chip">
                        <Cpu size={20} />
                      </div>
                      <div>
                        <strong>{board}</strong>
                        <small>
                          {flashInfo.firmware_available
                            ? `${flashInfo.firmware_filename} · ${(flashInfo.firmware_size / 1024 / 1024).toFixed(2)} MB`
                            : 'Нет собранного .bin на сервере'}
                        </small>
                      </div>
                    </div>
                    <div className="flash-progress-head">
                      <span>{flashProgress === 100 ? 'Готово' : flashProgress ? 'Идёт прошивка…' : 'Готово к прошивке'}</span>
                      <b>{flashProgress}%</b>
                    </div>
                    <div className="progress-track">
                      <span style={{ width: `${flashProgress}%` }} />
                    </div>
                    <div className="flash-stage-list">
                      {[
                        lang === 'RU' ? 'Подключение чипа' : 'Connect chip',
                        lang === 'RU' ? 'Запись образа' : 'Write firmware',
                        lang === 'RU' ? 'Проверка' : 'Verify image',
                        lang === 'RU' ? 'Перезагрузка' : 'Hard reset',
                      ].map((item, i) => (
                        <div className={flashProgress >= (i + 1) * 25 ? 'stage-done' : ''} key={item}>
                          <span>{flashProgress >= (i + 1) * 25 ? <Check size={11} /> : i + 1}</span>
                          {item}
                        </div>
                      ))}
                    </div>
                    <button className="flash-primary" onClick={() => void runFlash()} disabled={flashProgress > 0 && flashProgress < 100}>
                      {flashProgress > 0 && flashProgress < 100 ? <LoaderCircle size={15} className="spin" /> : <Zap size={15} />}
                      {flashProgress > 0 && flashProgress < 100 ? (lang === 'RU' ? 'Прошивка…' : 'Flashing…') : t.start}
                    </button>
                    {flashInfo.firmware_available && (
                      <a
                        className="download-button"
                        href="/api/flash/firmware.factory.bin"
                        download="jarvis-esp32s3.factory.bin"
                        style={{ textDecoration: 'none' }}
                      >
                        {lang === 'RU' ? 'Скачать .factory.bin' : 'Download .bin'} <ChevronDown size={14} />
                      </a>
                    )}
                  </Panel>

                  <Panel title={lang === 'RU' ? 'Serial консоль' : 'Serial console'} icon={Radio}>
                    <div className="console-head">
                      <span>
                        <i /> LIVE OUTPUT
                      </span>
                      <button onClick={() => setSerialLog([])} aria-label="Очистить консоль">
                        <Trash2 size={13} />
                      </button>
                    </div>
                    <div className="console-log" aria-live="polite">
                      {serialLog.map((line, i) => (
                        <p key={`${i}-${line}`}>
                          <span>{line.slice(0, 10)}</span> {line.slice(10)}
                        </p>
                      ))}
                    </div>
                    <div className="console-footer">
                      <span>460800 baud</span>
                      <span>UTF-8</span>
                    </div>
                  </Panel>

                  <div className="flasher-tip">
                    <Lightbulb size={15} />
                    <p>
                      <strong>{lang === 'RU' ? 'Важно перед прошивкой' : 'Before you begin'}</strong>
                      <br />
                      {lang === 'RU'
                        ? 'Используйте USB-кабель с передачей данных. Chrome разрешает Web Serial на localhost или HTTPS.'
                        : 'Use a USB data cable. Chrome enables Web Serial on localhost or HTTPS.'}
                    </p>
                  </div>
                </aside>
              </div>
            </>
          )}

          <footer className="page-footer">
            <span>J.A.R.V.I.S. HOME INTELLIGENCE</span>
            <span>
              LOCAL FIRST <i /> PRIVATE BY DESIGN
            </span>
          </footer>
        </main>
      </div>

      {toast && (
        <div className="toast">
          <span>
            <Check size={14} />
          </span>
          {toast}
          <button onClick={() => setToast('')} aria-label="Закрыть уведомление">
            <X size={14} />
          </button>
        </div>
      )}
    </div>
  )
}
