'use client'

import React, { useEffect, useMemo, useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  Bell,
  Check,
  ChevronRight,
  Clock,
  Home,
  LoaderCircle,
  MessageSquare,
  Mic,
  Play,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  Sparkles,
  Trash2,
  Volume2,
  X,
  Zap,
} from 'lucide-react'
import {
  createRoutine,
  createRoutineStructured,
  deleteRoutine,
  getHaEntities,
  runRoutine,
  toggleRoutine,
  updateRoutine,
  type HaAutomationEntity,
  type RoutineStepItem,
  type VoiceRoutineItem,
} from '@/lib/jarvis-api'

type ConditionItem =
  | { type: 'phrase'; phrases: string[] }
  | { type: 'cron'; hhmm: string; weekdays: string }
  | { type: 'time_range'; after_hour: number; before_hour: number }
  | { type: 'state'; entity_id: string; name?: string; to_state: string }

const DOMAIN_LABELS: Record<string, string> = {
  all: 'Все',
  light: 'Свет',
  switch: 'Выключатели',
  binary_sensor: 'Датчики (вкл/выкл)',
  sensor: 'Сенсоры',
  climate: 'Климат',
  cover: 'Шторы',
  media_player: 'Медиа',
  fan: 'Вентиляторы',
  person: 'Люди',
  script: 'Скрипты',
  scene: 'Сцены',
  input_boolean: 'Переключатели',
  vacuum: 'Пылесос',
  button: 'Кнопки',
}

const STATE_OPTIONS: { value: string; label: string }[] = [
  { value: 'on', label: 'Включено (on)' },
  { value: 'off', label: 'Выключено (off)' },
  { value: 'home', label: 'Дома (home)' },
  { value: 'not_home', label: 'Не дома (not_home)' },
  { value: 'open', label: 'Открыто (open)' },
  { value: 'closed', label: 'Закрыто (closed)' },
]

function actionOptionsForDomain(domain: string): { value: string; label: string }[] {
  if (domain === 'cover') {
    return [
      { value: 'open_cover', label: 'Открыть' },
      { value: 'close_cover', label: 'Закрыть' },
      { value: 'stop_cover', label: 'Остановить' },
    ]
  }
  if (domain === 'media_player') {
    return [
      { value: 'media_play', label: 'Продолжить' },
      { value: 'media_pause', label: 'Пауза' },
      { value: 'turn_on', label: 'Включить' },
      { value: 'turn_off', label: 'Выключить' },
    ]
  }
  if (domain === 'scene' || domain === 'script' || domain === 'button') {
    return [{ value: 'turn_on', label: 'Запустить' }]
  }
  return [
    { value: 'turn_on', label: 'Включить' },
    { value: 'turn_off', label: 'Выключить' },
    { value: 'toggle', label: 'Переключить' },
  ]
}

function stateLabelRu(st: string): string {
  const m: Record<string, string> = {
    on: 'вкл',
    off: 'выкл',
    home: 'дома',
    not_home: 'не дома',
    open: 'откр',
    closed: 'закр',
  }
  return m[st] || st
}

function svcLabelRu(svc: string): string {
  const m: Record<string, string> = {
    turn_on: 'Включить',
    turn_off: 'Выключить',
    toggle: 'Переключить',
    open_cover: 'Открыть',
    close_cover: 'Закрыть',
    stop_cover: 'Стоп',
    media_play: 'Играть',
    media_pause: 'Пауза',
  }
  return m[svc] || svc
}

export function AutomationBuilder({
  routines,
  onRoutinesChange,
  notify,
}: {
  routines: VoiceRoutineItem[]
  onRoutinesChange: (next: VoiceRoutineItem[]) => void
  notify: (msg: string) => void
}) {
  const [entities, setEntities] = useState<HaAutomationEntity[]>([])
  const [syncBusy, setSyncBusy] = useState(false)
  const [lastSyncText, setLastSyncText] = useState('')

  // Quick phrase bar
  const [quickText, setQuickText] = useState('')
  const [busy, setBusy] = useState(false)

  // Builder state
  const [builderOpen, setBuilderOpen] = useState(false)
  const [editId, setEditId] = useState<number | null>(null)
  const [title, setTitle] = useState('')
  const [conditions, setConditions] = useState<ConditionItem[]>([])
  const [actions, setActions] = useState<RoutineStepItem[]>([])

  // Picker modals
  const [modal, setModal] = useState<
    | null
    | { kind: 'pick_cond' }
    | { kind: 'pick_act' }
    | { kind: 'cond_phrase'; value: string }
    | { kind: 'cond_time'; mode: 'cron' | 'range'; hhmm: string; weekdays: string; after: number; before: number }
    | { kind: 'cond_device'; entity: HaAutomationEntity | null; toState: string }
    | { kind: 'act_device'; entity: HaAutomationEntity | null; service: string; brightness: string }
    | { kind: 'act_text'; stepKind: 'command' | 'speak' | 'telegram'; value: string }
    | { kind: 'act_delay'; seconds: number }
  >(null)

  const [devSearch, setDevSearch] = useState('')
  const [devDomain, setDevDomain] = useState('all')

  const syncEntities = async (silent = false) => {
    setSyncBusy(true)
    try {
      const prevCount = entities.length
      const res = await getHaEntities()
      if (res.ok && Array.isArray(res.entities)) {
        setEntities(res.entities)
        const diff = prevCount > 0 ? res.entities.length - prevCount : 0
        const nowStr = new Date().toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })
        setLastSyncText(`${res.entities.length} сущн. · ${nowStr}`)
        if (!silent) {
          notify(
            diff > 0
              ? `Синхронизировано с HA: ${res.entities.length} устройств (+${diff} новых)`
              : `Синхронизировано с HA: ${res.entities.length} устройств`,
          )
        }
      } else if (!silent) {
        notify('Не удалось загрузить сущности из Home Assistant')
      }
    } catch {
      if (!silent) notify('Ошибка подключения к Home Assistant')
    } finally {
      setSyncBusy(false)
    }
  }

  useEffect(() => {
    void syncEntities(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const filteredDevices = useMemo(() => {
    const q = devSearch.trim().toLowerCase()
    const isActionMode = modal?.kind === 'act_device'
    return entities.filter((e) => {
      if (isActionMode && ['sensor', 'binary_sensor', 'person', 'device_tracker'].includes(e.domain)) {
        return false
      }
      if (devDomain !== 'all' && e.domain !== devDomain) return false
      if (q && !e.name.toLowerCase().includes(q) && !e.entity_id.toLowerCase().includes(q)) return false
      return true
    })
  }, [entities, devSearch, devDomain, modal])

  const resetBuilder = () => {
    setEditId(null)
    setTitle('')
    setConditions([])
    setActions([])
    setModal(null)
  }

  const openEdit = (rt: VoiceRoutineItem) => {
    setEditId(rt.id)
    setTitle(rt.title || '')
    const trig = (rt.trigger || {}) as Record<string, unknown>
    const loadedConds: ConditionItem[] = []
    if (Array.isArray(trig.conditions) && trig.conditions.length > 0) {
      for (const rawC of trig.conditions) {
        const c = rawC as Record<string, unknown>
        if (c.type === 'phrase') {
          const ph = Array.isArray(c.phrases) ? c.phrases.map(String) : []
          if (ph.length) loadedConds.push({ type: 'phrase', phrases: ph })
        } else if (c.type === 'cron') {
          loadedConds.push({ type: 'cron', hhmm: String(c.hhmm || '23:00'), weekdays: String(c.weekdays || '') })
        } else if (c.type === 'time_range') {
          loadedConds.push({
            type: 'time_range',
            after_hour: Number(c.after_hour ?? 22),
            before_hour: Number(c.before_hour ?? 7),
          })
        } else if (c.type === 'state') {
          const eid = String(c.entity_id || '')
          const found = entities.find((x) => x.entity_id === eid)
          loadedConds.push({ type: 'state', entity_id: eid, name: found?.name, to_state: String(c.to_state || 'off') })
        }
      }
    } else if (rt.trigger_type === 'phrase') {
      const ph = Array.isArray(trig.phrases) ? trig.phrases.map(String) : [rt.title]
      loadedConds.push({ type: 'phrase', phrases: ph })
    } else if (rt.trigger_type === 'cron') {
      loadedConds.push({ type: 'cron', hhmm: String(trig.hhmm || '23:00'), weekdays: String(trig.weekdays || '') })
    } else if (rt.trigger_type === 'state') {
      const eid = String(trig.entity_id || '')
      const found = entities.find((x) => x.entity_id === eid)
      loadedConds.push({ type: 'state', entity_id: eid, name: found?.name, to_state: String(trig.to_state || 'off') })
    }
    setConditions(loadedConds)
    setActions(Array.isArray(rt.steps) && rt.steps.length ? rt.steps.map((s) => ({ ...s })) : [])
    setBuilderOpen(true)
  }

  const applyTemplate = (tpl: 'sleep' | 'away' | 'work' | 'guests') => {
    setEditId(null)
    setBuilderOpen(true)
    if (tpl === 'sleep') {
      setTitle('Пора спать')
      setConditions([{ type: 'phrase', phrases: ['пора спать', 'ночной протокол'] }])
      setActions([
        { kind: 'command', text: 'выключи весь свет', label: 'выключить весь свет' },
        { kind: 'command', text: 'включи ночник на 20 минут', label: 'ночник на 20 мин' },
        { kind: 'command', text: 'погода на завтра', label: 'погода на завтра' },
        { kind: 'speak', text: 'Ночной протокол активирован. Спокойной ночи, сэр.', label: 'спокойной ночи' },
      ])
    } else if (tpl === 'away') {
      setTitle('Я ушёл из дома')
      const radar = entities.find((e) => e.entity_id.includes('prisutstvie_radar'))
      setConditions([
        {
          type: 'state',
          entity_id: radar?.entity_id || 'binary_sensor.dzharvis_kolonka_test_prisutstvie_radar',
          name: radar?.name || 'Радар присутствия',
          to_state: 'off',
        },
      ])
      setActions([
        { kind: 'command', text: 'выключи весь свет', label: 'выключить свет' },
        { kind: 'command', text: 'включи охрану', label: 'включить охрану' },
        { kind: 'telegram', text: '🏠 Никого нет дома: свет выключен, охрана включена.', label: 'уведомить в TG' },
      ])
    } else if (tpl === 'work') {
      setTitle('Режим работы')
      setConditions([{ type: 'phrase', phrases: ['режим работы', 'протокол фокус'] }])
      setActions([
        { kind: 'command', text: 'протокол тишины', label: 'тишина и фокус' },
        { kind: 'speak', text: 'Режим фокуса включён. Не беспокою без срочности.', label: 'подтвердить' },
      ])
    } else {
      setTitle('К нам гости')
      setConditions([{ type: 'phrase', phrases: ['к нам гости', 'режим гостей'] }])
      setActions([
        { kind: 'command', text: 'к нам гости', label: 'режим гостей' },
        { kind: 'telegram', text: '🎉 Активирован режим гостей на 3 часа.', label: 'уведомить в TG' },
      ])
    }
  }

  const handleSave = async () => {
    if (!title.trim()) {
      notify('Укажите название сценария')
      return
    }
    if (conditions.length === 0) {
      notify('Добавьте хотя бы одно условие в блок «Если»')
      return
    }
    if (actions.length === 0) {
      notify('Добавьте хотя бы одно действие в блок «Тогда»')
      return
    }

    // Determine primary trigger_type for backend compatibility
    const phraseCond = conditions.find((c) => c.type === 'phrase') as { type: 'phrase'; phrases: string[] } | undefined
    const stateCond = conditions.find((c) => c.type === 'state') as { type: 'state'; entity_id: string; to_state: string } | undefined
    const cronCond = conditions.find((c) => c.type === 'cron') as { type: 'cron'; hhmm: string; weekdays: string } | undefined
    const rangeCond = conditions.find((c) => c.type === 'time_range') as
      | { type: 'time_range'; after_hour: number; before_hour: number }
      | undefined

    let triggerType: 'phrase' | 'cron' | 'state' = 'phrase'
    const trigObj: Record<string, unknown> = { conditions }

    if (phraseCond) {
      triggerType = 'phrase'
      trigObj.phrases = phraseCond.phrases
    } else if (stateCond) {
      triggerType = 'state'
      trigObj.entity_id = stateCond.entity_id
      trigObj.to_state = stateCond.to_state
      if (rangeCond) {
        trigObj.after_hour = rangeCond.after_hour
        trigObj.before_hour = rangeCond.before_hour
      }
    } else if (cronCond) {
      triggerType = 'cron'
      trigObj.hhmm = cronCond.hhmm
      trigObj.weekdays = cronCond.weekdays
    } else {
      triggerType = 'phrase'
      trigObj.phrases = [title.trim().toLowerCase()]
    }

    setBusy(true)
    try {
      const payload = {
        title: title.trim(),
        trigger_type: triggerType,
        trigger_json: JSON.stringify(trigObj),
        steps: actions,
      }
      const res = editId ? await updateRoutine(editId, payload) : await createRoutineStructured(payload)
      if (res.ok && res.routines) {
        onRoutinesChange(res.routines)
        notify(editId ? 'Сценарий обновлён' : 'Сценарий создан!')
        resetBuilder()
        setBuilderOpen(false)
      } else {
        notify(res.error || 'Не удалось сохранить сценарий')
      }
    } catch {
      notify('Ошибка сохранения сценария')
    } finally {
      setBusy(false)
    }
  }

  const handleQuickAdd = async () => {
    const txt = quickText.trim()
    if (!txt || busy) return
    setBusy(true)
    try {
      const res = await createRoutine(txt)
      if (res.ok && res.routines) {
        onRoutinesChange(res.routines)
        setQuickText('')
        notify(res.speech || 'Сценарий добавлен')
      } else {
        notify(res.error || 'Не удалось разобрать правило')
      }
    } catch {
      notify('Ошибка создания сценария')
    } finally {
      setBusy(false)
    }
  }

  const cardRowStyle: React.CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    gap: 12,
    padding: '12px 14px',
    borderRadius: 14,
    border: '1px solid rgba(15,23,42,0.08)',
    background: '#f7f8fa',
    cursor: 'pointer',
    width: '100%',
    textAlign: 'left',
  }

  const iconBubble = (bg: string, color: string): React.CSSProperties => ({
    width: 36,
    height: 36,
    borderRadius: 12,
    background: bg,
    color,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  })

  const renderConditionSummary = (c: ConditionItem) => {
    if (c.type === 'phrase') return { title: `Фраза: «${c.phrases.join(', ')}»`, sub: 'Голосовой триггер', bg: 'rgba(139,92,246,0.14)', color: '#7c3aed', icon: MessageSquare }
    if (c.type === 'cron') return { title: `В ${c.hhmm}`, sub: c.weekdays === '0,1,2,3,4' ? 'По будням' : c.weekdays === '5,6' ? 'По выходным' : 'Каждый день', bg: 'rgba(59,130,246,0.14)', color: '#2563eb', icon: Clock }
    if (c.type === 'time_range') return { title: `Время: с ${c.after_hour}:00 до ${c.before_hour}:00`, sub: 'Дополнительное условие времени', bg: 'rgba(59,130,246,0.14)', color: '#2563eb', icon: Clock }
    return { title: `${c.name || c.entity_id} → ${stateLabelRu(c.to_state)}`, sub: c.entity_id, bg: 'rgba(14,165,233,0.14)', color: '#0284c7', icon: Zap }
  }

  const renderActionSummary = (a: RoutineStepItem) => {
    if (a.kind === 'ha_service') {
      const data = (a.data as Record<string, unknown> | undefined) || {}
      const eid = String(data.entity_id || '')
      const ent = entities.find((x) => x.entity_id === eid)
      const bri = data.brightness_pct ? ` · ${data.brightness_pct}%` : ''
      return {
        title: `${svcLabelRu(a.service || 'turn_on')}: ${ent?.name || eid}${bri}`,
        sub: eid,
        bg: 'rgba(16,185,129,0.14)',
        color: '#059669',
        icon: Zap,
      }
    }
    if (a.kind === 'speak') return { title: `Сказать: «${a.text}»`, sub: 'Голосовой ответ', bg: 'rgba(245,158,11,0.14)', color: '#d97706', icon: Volume2 }
    if (a.kind === 'telegram') return { title: `Telegram: ${a.text}`, sub: 'Уведомление на телефон', bg: 'rgba(14,165,233,0.14)', color: '#0284c7', icon: Bell }
    if (a.kind === 'delay') return { title: `Задержка: ${a.seconds || 5} сек`, sub: 'Пауза перед следующим шагом', bg: 'rgba(100,116,139,0.14)', color: '#475569', icon: Clock }
    return { title: String(a.text || a.label || ''), sub: 'Команда Джарвису', bg: 'rgba(99,102,241,0.14)', color: '#4f46e5', icon: Mic }
  }

  return (
    <div style={{ display: 'grid', gap: 18 }}>
      {/* Header */}
      <div className="page-heading subpage-heading" style={{ marginBottom: 0 }}>
        <div>
          <div className="eyebrow">ЕСЛИ → И → ТОГДА · HOME ASSISTANT · ГОЛОС &amp; TELEGRAM</div>
          <h1>Автоматизации и сценарии</h1>
          <p>
            Собирайте сценарии как в Алисе с реальными устройствами из Home Assistant, или просто скажите Джарвису «если я сказал…, то…».
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <button
            type="button"
            className="outline-button"
            style={{ padding: '7px 12px', fontSize: 12.5 }}
            disabled={syncBusy}
            onClick={() => void syncEntities(false)}
          >
            {syncBusy ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}
            {lastSyncText ? `Синхр. HA (${lastSyncText})` : 'Синхронизировать HA'}
          </button>
          <button
            type="button"
            className="primary-button"
            style={{ padding: '7px 14px', fontSize: 12.5 }}
            onClick={() => {
              resetBuilder()
              setBuilderOpen(true)
            }}
          >
            <Plus size={14} /> Новый сценарий
          </button>
        </div>
      </div>

      {/* Quick natural language + Templates */}
      <div className="panel">
        <div className="skill-prompt" style={{ marginBottom: 10 }}>
          <input
            placeholder="Быстро: Если я сказал «пора спать», то выключи свет и включи ночник на 20 мин"
            value={quickText}
            onChange={(e) => setQuickText(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && void handleQuickAdd()}
          />
          <button onClick={() => void handleQuickAdd()} disabled={busy}>
            {busy ? <LoaderCircle size={13} className="spin" /> : <Sparkles size={13} />}
            Создать
          </button>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {([
            ['sleep', '🌙 Пора спать'],
            ['away', '🚪 Я ушёл из дома'],
            ['work', '🧠 Режим работы'],
            ['guests', '🎉 К нам гости'],
          ] as const).map(([k, lbl]) => (
            <button
              key={k}
              type="button"
              className="outline-button"
              style={{ padding: '4px 11px', fontSize: 12 }}
              onClick={() => applyTemplate(k)}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      {/* Alice-style Scenario Builder */}
      {builderOpen && (
        <div className="panel" style={{ maxWidth: 760, display: 'grid', gap: 18 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <h2 style={{ margin: 0, fontSize: 20, fontWeight: 700 }}>
              {editId ? 'Редактировать сценарий' : 'Новый сценарий'}
            </h2>
            <button
              type="button"
              className="outline-button"
              style={{ padding: '4px 10px', fontSize: 12 }}
              onClick={() => {
                setBuilderOpen(false)
                resetBuilder()
              }}
            >
              <X size={13} /> Закрыть
            </button>
          </div>

          {/* Title */}
          <div style={{ display: 'grid', gap: 8 }}>
            <strong style={{ fontSize: 14 }}>Название сценария</strong>
            <div style={{ ...cardRowStyle, cursor: 'text', padding: '8px 12px' }}>
              <span style={iconBubble('rgba(245,158,11,0.16)', '#d97706')}>
                <Home size={18} />
              </span>
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Укажите имя сценария (например: Кино вечер)"
                style={{
                  border: 'none',
                  background: 'transparent',
                  outline: 'none',
                  width: '100%',
                  fontSize: 14.5,
                  fontWeight: 500,
                }}
              />
            </div>
          </div>

          {/* IF (Если ... И ...) */}
          <div style={{ display: 'grid', gap: 8 }}>
            <div>
              <strong style={{ fontSize: 14 }}>Если</strong>
              <div style={{ fontSize: 12.5, color: '#86868b', marginTop: 2 }}>
                Эти события запускают сценарий (несколько условий объединяются через «И»)
              </div>
            </div>
            {conditions.map((c, idx) => {
              const info = renderConditionSummary(c)
              const Icon = info.icon
              return (
                <React.Fragment key={idx}>
                  {idx > 0 && (
                    <div style={{ display: 'flex', justifyContent: 'center' }}>
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 700,
                          padding: '2px 10px',
                          borderRadius: 999,
                          background: 'rgba(139,92,246,0.12)',
                          color: '#7c3aed',
                        }}
                      >
                        И
                      </span>
                    </div>
                  )}
                  <div style={{ ...cardRowStyle, cursor: 'default' }}>
                    <span style={iconBubble(info.bg, info.color)}>
                      <Icon size={18} />
                    </span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontSize: 14, fontWeight: 600 }}>{info.title}</div>
                      <div style={{ fontSize: 12, color: '#86868b', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {info.sub}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="remove-skill"
                      onClick={() => setConditions(conditions.filter((_, i) => i !== idx))}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </React.Fragment>
              )
            })}
            <button type="button" className="auto-card-row" style={cardRowStyle} onClick={() => setModal({ kind: 'pick_cond' })}>
              <span style={iconBubble('rgba(15,23,42,0.08)', '#334155')}>
                <Play size={16} />
              </span>
              <span style={{ flex: 1, fontSize: 14.5, fontWeight: 500 }}>
                {conditions.length === 0 ? 'Добавить условие' : 'Добавить ещё условие (И …)'}
              </span>
              <ChevronRight size={16} color="#94a3b8" />
            </button>
          </div>

          {/* THEN (Тогда ...) */}
          <div style={{ display: 'grid', gap: 8 }}>
            <div>
              <strong style={{ fontSize: 14 }}>Тогда</strong>
              <div style={{ fontSize: 12.5, color: '#86868b', marginTop: 2 }}>
                Эти действия выполнятся по порядку после запуска сценария
              </div>
            </div>
            {actions.map((a, idx) => {
              const info = renderActionSummary(a)
              const Icon = info.icon
              return (
                <div key={idx} style={{ ...cardRowStyle, cursor: 'default' }}>
                  <span style={iconBubble(info.bg, info.color)}>
                    <Icon size={18} />
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 14, fontWeight: 600 }}>{info.title}</div>
                    <div style={{ fontSize: 12, color: '#86868b', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {info.sub}
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 4 }}>
                    {idx > 0 && (
                      <button
                        type="button"
                        className="outline-button"
                        style={{ padding: '4px 6px' }}
                        onClick={() => {
                          const nxt = [...actions]
                          ;[nxt[idx - 1], nxt[idx]] = [nxt[idx], nxt[idx - 1]]
                          setActions(nxt)
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                    )}
                    {idx < actions.length - 1 && (
                      <button
                        type="button"
                        className="outline-button"
                        style={{ padding: '4px 6px' }}
                        onClick={() => {
                          const nxt = [...actions]
                          ;[nxt[idx + 1], nxt[idx]] = [nxt[idx], nxt[idx + 1]]
                          setActions(nxt)
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                    )}
                    <button
                      type="button"
                      className="remove-skill"
                      onClick={() => setActions(actions.filter((_, i) => i !== idx))}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              )
            })}
            <button type="button" className="auto-card-row" style={cardRowStyle} onClick={() => setModal({ kind: 'pick_act' })}>
              <span style={iconBubble('rgba(15,23,42,0.08)', '#334155')}>
                <Plus size={18} />
              </span>
              <span style={{ flex: 1, fontSize: 14.5, fontWeight: 500 }}>Добавить действие</span>
              <ChevronRight size={16} color="#94a3b8" />
            </button>
          </div>

          <div style={{ display: 'flex', justifyContent: 'center', paddingTop: 6 }}>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSave()}
              style={{
                padding: '12px 36px',
                borderRadius: 999,
                border: 'none',
                background: '#7c3aed',
                color: '#fff',
                fontSize: 14.5,
                fontWeight: 600,
                cursor: 'pointer',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 8,
                boxShadow: '0 8px 20px rgba(124,58,237,0.28)',
              }}
            >
              {busy ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}
              {editId ? 'Сохранить сценарий' : 'Создать сценарий'}
            </button>
          </div>
        </div>
      )}

      {/* Saved Scenarios List */}
      <div className="panel">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 }}>
          <strong style={{ fontSize: 15 }}>Сохранённые сценарии ({routines.length})</strong>
        </div>
        {routines.length === 0 ? (
          <p style={{ color: '#86868b', fontSize: 13.5, margin: 0 }}>
            Сценариев пока нет. Нажмите «Новый сценарий» или выберите шаблон выше.
          </p>
        ) : (
          routines.map((rt) => {
            const trig = (rt.trigger || {}) as Record<string, unknown>
            const condSummary = Array.isArray(trig.conditions) && trig.conditions.length > 0
              ? trig.conditions
                  .map((rawC) => {
                    const c = rawC as Record<string, unknown>
                    if (c.type === 'phrase') return `«${Array.isArray(c.phrases) ? c.phrases[0] : rt.title}»`
                    if (c.type === 'cron') return `в ${c.hhmm}`
                    if (c.type === 'time_range') return `${c.after_hour}:00–${c.before_hour}:00`
                    const eid = String(c.entity_id || '')
                    const ent = entities.find((x) => x.entity_id === eid)
                    return `${ent?.name || eid} = ${stateLabelRu(String(c.to_state || ''))}`
                  })
                  .join(' И ')
              : rt.trigger_type === 'phrase'
                ? `«${Array.isArray(trig.phrases) ? trig.phrases.join(', ') : rt.title}»`
                : rt.trigger_type === 'cron'
                  ? `в ${String(trig.hhmm || '--:--')}`
                  : `${String(trig.entity_id || 'датчик')} → ${stateLabelRu(String(trig.to_state || 'off'))}`

            return (
              <div className="skill-row" key={rt.id}>
                <span className="skill-glyph">
                  <Zap size={16} />
                </span>
                <div>
                  <strong>{rt.title}</strong>
                  <small>
                    ЕСЛИ {condSummary} → ТО: {rt.action_text}
                  </small>
                </div>
                <button
                  type="button"
                  className="outline-button"
                  style={{ padding: '5px 8px' }}
                  title="Редактировать"
                  onClick={() => openEdit(rt)}
                >
                  <Settings2 size={13} />
                </button>
                <button
                  type="button"
                  className="outline-button"
                  style={{ padding: '5px 8px' }}
                  title="Запустить сейчас"
                  onClick={() =>
                    void runRoutine(rt.id).then((res) => {
                      notify(res.speech || 'Сценарий выполнен')
                    })
                  }
                >
                  <Play size={13} />
                </button>
                <button
                  type="button"
                  className="outline-button"
                  style={{
                    padding: '5px 10px',
                    fontSize: 12,
                    color: rt.enabled ? '#059669' : '#86868b',
                  }}
                  onClick={() =>
                    void toggleRoutine(rt.id).then((res) => {
                      if (res.routines) onRoutinesChange(res.routines)
                    })
                  }
                >
                  {rt.enabled ? 'Вкл' : 'Выкл'}
                </button>
                <button
                  type="button"
                  className="remove-skill"
                  onClick={() =>
                    void deleteRoutine(rt.id).then((res) => {
                      if (res.routines) onRoutinesChange(res.routines)
                    })
                  }
                >
                  <Trash2 size={14} />
                </button>
              </div>
            )
          })
        )}
      </div>

      {/* Modal Overlay */}
      {modal && (
        <div
          onClick={() => setModal(null)}
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(15,23,42,0.45)',
            backdropFilter: 'blur(4px)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 999,
            padding: 16,
          }}
        >
          <div
            className="auto-modal-surface"
            onClick={(e) => e.stopPropagation()}
            style={{
              background: '#fff',
              borderRadius: 20,
              width: '100%',
              maxWidth: 520,
              maxHeight: '85vh',
              display: 'flex',
              flexDirection: 'column',
              overflow: 'hidden',
              boxShadow: '0 24px 60px rgba(15,23,42,0.22)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '16px 20px', borderBottom: '1px solid rgba(15,23,42,0.08)' }}>
              <strong style={{ fontSize: 17 }}>
                {modal.kind === 'pick_cond' && 'Добавить условие'}
                {modal.kind === 'pick_act' && 'Добавить действие'}
                {modal.kind === 'cond_phrase' && 'Условие: Фраза'}
                {modal.kind === 'cond_time' && 'Условие: Время'}
                {modal.kind === 'cond_device' && 'Условие: Устройство'}
                {modal.kind === 'act_device' && 'Действие: Устройство'}
                {modal.kind === 'act_text' && (modal.stepKind === 'speak' ? 'Озвучить фразу' : modal.stepKind === 'telegram' ? 'Уведомление в Telegram' : 'Команда Джарвису')}
                {modal.kind === 'act_delay' && 'Задержка'}
              </strong>
              <button type="button" className="remove-skill" onClick={() => setModal(null)}>
                <X size={18} />
              </button>
            </div>

            <div style={{ padding: 18, overflowY: 'auto', display: 'grid', gap: 10 }}>
              {/* Pick Condition */}
              {modal.kind === 'pick_cond' && (
                <>
                  <button type="button" style={cardRowStyle} onClick={() => setModal({ kind: 'cond_phrase', value: '' })}>
                    <span style={iconBubble('rgba(139,92,246,0.16)', '#7c3aed')}><MessageSquare size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Фраза</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Когда я говорю «…»</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                  <button
                    type="button"
                    style={cardRowStyle}
                    onClick={() => setModal({ kind: 'cond_time', mode: conditions.some((c) => c.type === 'phrase') ? 'range' : 'cron', hhmm: '23:00', weekdays: '', after: 22, before: 7 })}
                  >
                    <span style={iconBubble('rgba(59,130,246,0.16)', '#2563eb')}><Clock size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Время</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Расписание или интервал часов</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                  <button
                    type="button"
                    style={cardRowStyle}
                    onClick={() => {
                      setDevSearch('')
                      setDevDomain('all')
                      setModal({ kind: 'cond_device', entity: null, toState: 'on' })
                    }}
                  >
                    <span style={iconBubble('rgba(14,165,233,0.16)', '#0284c7')}><Zap size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Устройство / датчик HA</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Свет, радар, ТВ, дверь, человек… ({entities.length})</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                </>
              )}

              {/* Pick Action */}
              {modal.kind === 'pick_act' && (
                <>
                  <button
                    type="button"
                    style={cardRowStyle}
                    onClick={() => {
                      setDevSearch('')
                      setDevDomain('all')
                      setModal({ kind: 'act_device', entity: null, service: 'turn_on', brightness: '' })
                    }}
                  >
                    <span style={iconBubble('rgba(16,185,129,0.16)', '#059669')}><Zap size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Устройство</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Выбрать устройство из Home Assistant</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                  <button type="button" style={cardRowStyle} onClick={() => setModal({ kind: 'act_text', stepKind: 'command', value: '' })}>
                    <span style={iconBubble('rgba(99,102,241,0.16)', '#4f46e5')}><Mic size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Команда Джарвису</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Например: включи ночник на 20 минут</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                  <button type="button" style={cardRowStyle} onClick={() => setModal({ kind: 'act_text', stepKind: 'speak', value: '' })}>
                    <span style={iconBubble('rgba(245,158,11,0.16)', '#d97706')}><Volume2 size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Озвучить фразу</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Что ответит Джарвис</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                  <button type="button" style={cardRowStyle} onClick={() => setModal({ kind: 'act_text', stepKind: 'telegram', value: '' })}>
                    <span style={iconBubble('rgba(14,165,233,0.16)', '#0284c7')}><Bell size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Уведомление на телефон</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Отправить сообщение в Telegram</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                  <button type="button" style={cardRowStyle} onClick={() => setModal({ kind: 'act_delay', seconds: 5 })}>
                    <span style={iconBubble('rgba(100,116,139,0.16)', '#475569')}><Clock size={18} /></span>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>Задержка</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>Подождать N секунд</div>
                    </div>
                    <ChevronRight size={16} color="#94a3b8" />
                  </button>
                </>
              )}

              {/* Condition: Phrase */}
              {modal.kind === 'cond_phrase' && (
                <div style={{ display: 'grid', gap: 12 }}>
                  <input
                    autoFocus
                    placeholder="Например: пора спать, ночной протокол"
                    value={modal.value}
                    onChange={(e) => setModal({ ...modal, value: e.target.value })}
                    style={{ padding: '10px 14px', borderRadius: 12, border: '1px solid rgba(15,23,42,0.15)', fontSize: 14 }}
                  />
                  <div style={{ fontSize: 12, color: '#86868b' }}>Можно указать несколько синонимов через запятую.</div>
                  <button
                    type="button"
                    style={{ padding: '10px 16px', borderRadius: 12, border: 'none', background: '#7c3aed', color: '#fff', fontWeight: 600, cursor: 'pointer' }}
                    onClick={() => {
                      const ph = modal.value.split(',').map((s) => s.trim().toLowerCase()).filter(Boolean)
                      if (!ph.length) return
                      setConditions([...conditions, { type: 'phrase', phrases: ph }])
                      if (!title) setTitle(ph[0].charAt(0).toUpperCase() + ph[0].slice(1))
                      setModal(null)
                    }}
                  >
                    Добавить
                  </button>
                </div>
              )}

              {/* Condition: Time */}
              {modal.kind === 'cond_time' && (
                <div style={{ display: 'grid', gap: 12 }}>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      type="button"
                      className={modal.mode === 'cron' ? 'primary-button' : 'outline-button'}
                      style={{ flex: 1, justifyContent: 'center' }}
                      onClick={() => setModal({ ...modal, mode: 'cron' })}
                    >
                      Точное время
                    </button>
                    <button
                      type="button"
                      className={modal.mode === 'range' ? 'primary-button' : 'outline-button'}
                      style={{ flex: 1, justifyContent: 'center' }}
                      onClick={() => setModal({ ...modal, mode: 'range' })}
                    >
                      Интервал часов
                    </button>
                  </div>
                  {modal.mode === 'cron' ? (
                    <>
                      <input type="time" value={modal.hhmm} onChange={(e) => setModal({ ...modal, hhmm: e.target.value })} style={{ padding: 10, borderRadius: 12, border: '1px solid rgba(15,23,42,0.15)', fontSize: 16 }} />
                      <div style={{ display: 'flex', gap: 6 }}>
                        {([['', 'Каждый день'], ['0,1,2,3,4', 'Будни'], ['5,6', 'Выходные']] as const).map(([v, l]) => (
                          <button key={v} type="button" className={modal.weekdays === v ? 'primary-button' : 'outline-button'} style={{ flex: 1, justifyContent: 'center', fontSize: 12.5 }} onClick={() => setModal({ ...modal, weekdays: v })}>
                            {l}
                          </button>
                        ))}
                      </div>
                    </>
                  ) : (
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                      <label style={{ display: 'grid', gap: 4, fontSize: 12.5 }}>
                        С (час)
                        <input type="number" min={0} max={23} value={modal.after} onChange={(e) => setModal({ ...modal, after: Number(e.target.value) })} style={{ padding: 8, borderRadius: 10, border: '1px solid rgba(15,23,42,0.15)' }} />
                      </label>
                      <label style={{ display: 'grid', gap: 4, fontSize: 12.5 }}>
                        До (час)
                        <input type="number" min={0} max={23} value={modal.before} onChange={(e) => setModal({ ...modal, before: Number(e.target.value) })} style={{ padding: 8, borderRadius: 10, border: '1px solid rgba(15,23,42,0.15)' }} />
                      </label>
                    </div>
                  )}
                  <button
                    type="button"
                    style={{ padding: '10px 16px', borderRadius: 12, border: 'none', background: '#7c3aed', color: '#fff', fontWeight: 600, cursor: 'pointer' }}
                    onClick={() => {
                      if (modal.mode === 'cron') setConditions([...conditions, { type: 'cron', hhmm: modal.hhmm, weekdays: modal.weekdays }])
                      else setConditions([...conditions, { type: 'time_range', after_hour: modal.after, before_hour: modal.before }])
                      setModal(null)
                    }}
                  >
                    Добавить
                  </button>
                </div>
              )}

              {/* Searchable Device Picker (for Condition OR Action) */}
              {(modal.kind === 'cond_device' || modal.kind === 'act_device') && !modal.entity && (
                <div style={{ display: 'grid', gap: 10 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 12px', borderRadius: 12, border: '1px solid rgba(15,23,42,0.12)', background: '#f8fafc' }}>
                    <Search size={15} color="#64748b" />
                    <input
                      autoFocus
                      placeholder="Поиск устройства по имени или entity_id…"
                      value={devSearch}
                      onChange={(e) => setDevSearch(e.target.value)}
                      style={{ border: 'none', background: 'transparent', outline: 'none', width: '100%', fontSize: 13.5 }}
                    />
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                    {(modal.kind === 'act_device'
                      ? ['all', 'light', 'switch', 'climate', 'cover', 'media_player', 'fan', 'input_boolean', 'script', 'scene', 'vacuum']
                      : ['all', 'binary_sensor', 'sensor', 'light', 'switch', 'person', 'cover', 'media_player', 'climate']
                    ).map((dom) => (
                      <button
                        key={dom}
                        type="button"
                        onClick={() => setDevDomain(dom)}
                        style={{
                          padding: '4px 10px',
                          borderRadius: 999,
                          fontSize: 11.5,
                          fontWeight: 600,
                          border: '1px solid rgba(15,23,42,0.1)',
                          background: devDomain === dom ? '#7c3aed' : '#fff',
                          color: devDomain === dom ? '#fff' : '#334155',
                          cursor: 'pointer',
                        }}
                      >
                        {DOMAIN_LABELS[dom] || dom}
                      </button>
                    ))}
                  </div>
                  <div style={{ maxHeight: 340, overflowY: 'auto', display: 'grid', gap: 6 }}>
                    {filteredDevices.length === 0 ? (
                      <div style={{ padding: 20, textAlign: 'center', color: '#86868b', fontSize: 13 }}>
                        Устройства не найдены. Нажмите «Синхронизировать HA».
                      </div>
                    ) : (
                      filteredDevices.map((ent) => (
                        <button
                          key={ent.entity_id}
                          type="button"
                          style={{ ...cardRowStyle, padding: '10px 12px' }}
                          onClick={() => {
                            if (modal.kind === 'cond_device') {
                              const defSt = ent.domain === 'person' ? 'not_home' : ent.domain === 'cover' ? 'closed' : 'off'
                              setModal({ ...modal, entity: ent, toState: defSt })
                            } else {
                              const opts = actionOptionsForDomain(ent.domain)
                              setModal({ ...modal, entity: ent, service: opts[0].value })
                            }
                          }}
                        >
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontSize: 13.5, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                              {ent.name}
                            </div>
                            <div style={{ fontSize: 11.5, color: '#86868b', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                              {DOMAIN_LABELS[ent.domain] || ent.domain} · {ent.entity_id}
                            </div>
                          </div>
                          <span
                            style={{
                              fontSize: 11,
                              fontWeight: 600,
                              padding: '3px 8px',
                              borderRadius: 999,
                              background: ent.state === 'on' || ent.state === 'home' ? 'rgba(16,185,129,0.14)' : 'rgba(100,116,139,0.12)',
                              color: ent.state === 'on' || ent.state === 'home' ? '#059669' : '#475569',
                              flexShrink: 0,
                            }}
                          >
                            {ent.state}{ent.unit ? ` ${ent.unit}` : ''}
                          </span>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              )}

              {/* Condition: Device State picked */}
              {modal.kind === 'cond_device' && modal.entity && (
                <div style={{ display: 'grid', gap: 12 }}>
                  <div style={{ ...cardRowStyle, cursor: 'default' }}>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>{modal.entity.name}</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>{modal.entity.entity_id}</div>
                    </div>
                    <button type="button" className="outline-button" style={{ fontSize: 12 }} onClick={() => setModal({ ...modal, entity: null })}>
                      Сменить
                    </button>
                  </div>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>Когда состояние равно:</div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {STATE_OPTIONS.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setModal({ ...modal, toState: opt.value })}
                        style={{
                          padding: '7px 12px',
                          borderRadius: 10,
                          fontSize: 12.5,
                          fontWeight: 600,
                          border: '1px solid rgba(15,23,42,0.12)',
                          background: modal.toState === opt.value ? '#7c3aed' : '#fff',
                          color: modal.toState === opt.value ? '#fff' : '#334155',
                          cursor: 'pointer',
                        }}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  <input
                    placeholder="Или своё значение состояния"
                    value={modal.toState}
                    onChange={(e) => setModal({ ...modal, toState: e.target.value })}
                    style={{ padding: '9px 12px', borderRadius: 10, border: '1px solid rgba(15,23,42,0.15)' }}
                  />
                  <button
                    type="button"
                    style={{ padding: '10px 16px', borderRadius: 12, border: 'none', background: '#7c3aed', color: '#fff', fontWeight: 600, cursor: 'pointer' }}
                    onClick={() => {
                      const e = modal.entity!
                      setConditions([...conditions, { type: 'state', entity_id: e.entity_id, name: e.name, to_state: modal.toState.trim() || 'on' }])
                      setModal(null)
                    }}
                  >
                    Добавить условие
                  </button>
                </div>
              )}

              {/* Action: Device picked */}
              {modal.kind === 'act_device' && modal.entity && (
                <div style={{ display: 'grid', gap: 12 }}>
                  <div style={{ ...cardRowStyle, cursor: 'default' }}>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600 }}>{modal.entity.name}</div>
                      <div style={{ fontSize: 12, color: '#86868b' }}>{modal.entity.entity_id}</div>
                    </div>
                    <button type="button" className="outline-button" style={{ fontSize: 12 }} onClick={() => setModal({ ...modal, entity: null })}>
                      Сменить
                    </button>
                  </div>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>Действие:</div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {actionOptionsForDomain(modal.entity.domain).map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setModal({ ...modal, service: opt.value })}
                        style={{
                          padding: '8px 14px',
                          borderRadius: 10,
                          fontSize: 13,
                          fontWeight: 600,
                          border: '1px solid rgba(15,23,42,0.12)',
                          background: modal.service === opt.value ? '#059669' : '#fff',
                          color: modal.service === opt.value ? '#fff' : '#334155',
                          cursor: 'pointer',
                        }}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  {modal.entity.domain === 'light' && modal.service === 'turn_on' && (
                    <label style={{ display: 'grid', gap: 4, fontSize: 12.5 }}>
                      Яркость, % (необязательно)
                      <input
                        type="number"
                        min={1}
                        max={100}
                        placeholder="например 50"
                        value={modal.brightness}
                        onChange={(e) => setModal({ ...modal, brightness: e.target.value })}
                        style={{ padding: '8px 12px', borderRadius: 10, border: '1px solid rgba(15,23,42,0.15)' }}
                      />
                    </label>
                  )}
                  <button
                    type="button"
                    style={{ padding: '10px 16px', borderRadius: 12, border: 'none', background: '#059669', color: '#fff', fontWeight: 600, cursor: 'pointer' }}
                    onClick={() => {
                      const e = modal.entity!
                      const data: Record<string, unknown> = { entity_id: e.entity_id }
                      if (modal.brightness && Number(modal.brightness) > 0) {
                        data.brightness_pct = Math.max(1, Math.min(100, Number(modal.brightness)))
                      }
                      const lbl = `${svcLabelRu(modal.service)}: ${e.name}`
                      setActions([...actions, { kind: 'ha_service', domain: e.domain, service: modal.service, data, label: lbl.slice(0, 60) }])
                      setModal(null)
                    }}
                  >
                    Добавить действие
                  </button>
                </div>
              )}

              {/* Action: Text (command / speak / telegram) */}
              {modal.kind === 'act_text' && (
                <div style={{ display: 'grid', gap: 12 }}>
                  <input
                    autoFocus
                    placeholder={
                      modal.stepKind === 'speak'
                        ? 'Фраза, которую скажет Джарвис'
                        : modal.stepKind === 'telegram'
                          ? 'Текст сообщения в Telegram'
                          : 'Команда (например: включи ночник на 20 минут)'
                    }
                    value={modal.value}
                    onChange={(e) => setModal({ ...modal, value: e.target.value })}
                    style={{ padding: '10px 14px', borderRadius: 12, border: '1px solid rgba(15,23,42,0.15)', fontSize: 14 }}
                  />
                  <button
                    type="button"
                    style={{ padding: '10px 16px', borderRadius: 12, border: 'none', background: '#7c3aed', color: '#fff', fontWeight: 600, cursor: 'pointer' }}
                    onClick={() => {
                      const v = modal.value.trim()
                      if (!v) return
                      setActions([...actions, { kind: modal.stepKind, text: v, label: v.slice(0, 60) }])
                      setModal(null)
                    }}
                  >
                    Добавить
                  </button>
                </div>
              )}

              {/* Action: Delay */}
              {modal.kind === 'act_delay' && (
                <div style={{ display: 'grid', gap: 12 }}>
                  <input
                    type="number"
                    min={1}
                    max={60}
                    value={modal.seconds}
                    onChange={(e) => setModal({ ...modal, seconds: Math.max(1, Math.min(60, Number(e.target.value) || 1)) })}
                    style={{ padding: '10px 14px', borderRadius: 12, border: '1px solid rgba(15,23,42,0.15)', fontSize: 15 }}
                  />
                  <button
                    type="button"
                    style={{ padding: '10px 16px', borderRadius: 12, border: 'none', background: '#7c3aed', color: '#fff', fontWeight: 600, cursor: 'pointer' }}
                    onClick={() => {
                      setActions([...actions, { kind: 'delay', seconds: modal.seconds, label: `пауза ${modal.seconds} сек` }])
                      setModal(null)
                    }}
                  >
                    Добавить задержку
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
