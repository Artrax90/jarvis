'use client'

import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  Camera,
  Cloud,
  Cpu,
  FolderPlus,
  LoaderCircle,
  MapPin,
  MessageSquare,
  Monitor,
  Navigation,
  Radar,
  RefreshCw,
  Thermometer,
  Wind,
} from 'lucide-react'

type HudData = {
  ok: boolean
  climate: { co2: number | null; temp: number | null; humidity: number | null }
  radar: { presence: boolean; motion: boolean; distance_cm: number | null }
  weather: { city: string; temp: number | null; condition: string }
  display_brightness: number
  pc: {
    ok: boolean
    offline?: boolean
    hostname?: string
    cpu_pct?: number | null
    ram_pct?: number | null
    disk_free_gb?: number | null
    error?: string
  }
  turns: { role: string; text: string; created_at?: string }[]
  home_address?: string
  work_address?: string
  has_tomtom_key?: boolean
  adaptive_display?: {
    enabled: boolean
    night_start: string
    night_end: string
    night_bri: number
    day_bri: number
    night_vol: number
    day_vol: number
    last_phase?: string
  }
}

type TravelResult = {
  ok: boolean
  origin?: string
  destination?: string
  distance_km?: number
  duration_text?: string
  traffic_delay_min?: number
  source?: string
  speech?: string
  error?: string
}

export function LiveWidgets({ notify }: { notify: (msg: string) => void }) {
  const [hud, setHud] = useState<HudData | null>(null)
  const [loading, setLoading] = useState(false)
  const [dest, setDest] = useState('центр')
  const [mode, setMode] = useState<'driving' | 'walking'>('driving')
  const [travel, setTravel] = useState<TravelResult | null>(null)
  const [travelBusy, setTravelBusy] = useState(false)
  const [homeAddr, setHomeAddr] = useState('')
  const [workAddr, setWorkAddr] = useState('')
  const [addrDirty, setAddrDirty] = useState(false)
  const [addrBusy, setAddrBusy] = useState(false)
  const addrDirtyRef = useRef(false)
  const [tomtomKey, setTomtomKey] = useState('')
  const [hasTomtomKey, setHasTomtomKey] = useState(false)
  const [adEnabled, setAdEnabled] = useState(false)
  const [adNightStart, setAdNightStart] = useState('23:30')
  const [adNightEnd, setAdNightEnd] = useState('07:30')
  const [adNightBri, setAdNightBri] = useState(20)
  const [adDayBri, setAdDayBri] = useState(100)
  const [adNightVol, setAdNightVol] = useState(30)
  const [adDayVol, setAdDayVol] = useState(50)
  const [adDirty, setAdDirty] = useState(false)
  const [adBusy, setAdBusy] = useState(false)
  const adDirtyRef = useRef(false)
  const [camKey, setCamKey] = useState(0)
  const [camVisible, setCamVisible] = useState(false)
  const [projName, setProjName] = useState('')

  const loadHud = useCallback(async () => {
    setLoading(true)
    try {
      const r = await fetch('/api/live/hud', { credentials: 'include' })
      if (r.ok) {
        const d = (await r.json()) as HudData
        setHud(d)
        if (!addrDirtyRef.current) {
          setHomeAddr(d.home_address || '')
          setWorkAddr(d.work_address || '')
        }
        setHasTomtomKey(Boolean(d.has_tomtom_key))
        if (!adDirtyRef.current && d.adaptive_display) {
          setAdEnabled(Boolean(d.adaptive_display.enabled))
          setAdNightStart(d.adaptive_display.night_start || '23:30')
          setAdNightEnd(d.adaptive_display.night_end || '07:30')
          setAdNightBri(Number(d.adaptive_display.night_bri ?? 20))
          setAdDayBri(Number(d.adaptive_display.day_bri ?? 100))
          setAdNightVol(Number(d.adaptive_display.night_vol ?? 30))
          setAdDayVol(Number(d.adaptive_display.day_vol ?? 50))
        }
      }
    } catch {
      // ignore
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadHud()
    const id = setInterval(() => void loadHud(), 5000)
    return () => clearInterval(id)
  }, [loadHud])

  const checkTravel = async () => {
    if (!dest.trim() || travelBusy) return
    setTravelBusy(true)
    try {
      const r = await fetch(`/api/travel?to=${encodeURIComponent(dest.trim())}&mode=${mode}`, { credentials: 'include' })
      const d = (await r.json()) as TravelResult
      setTravel(d)
    } catch {
      setTravel({ ok: false, error: 'Ошибка запроса маршрута' })
    } finally {
      setTravelBusy(false)
    }
  }

  const saveAddresses = async () => {
    setAddrBusy(true)
    try {
      const r = await fetch('/api/live/addresses', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ home_address: homeAddr.trim(), work_address: workAddr.trim() }),
      })
      const d = (await r.json()) as { ok: boolean; home_address?: string; work_address?: string }
      if (d.ok) {
        setHomeAddr(d.home_address || '')
        setWorkAddr(d.work_address || '')
        addrDirtyRef.current = false
        setAddrDirty(false)
        notify('Адреса сохранены')
      } else {
        notify('Не удалось сохранить адреса')
      }
    } catch {
      notify('Ошибка сохранения адресов')
    } finally {
      setAddrBusy(false)
    }
  }

  const saveTrafficKey = async (clear = false) => {
    try {
      const r = await fetch('/api/live/traffic_key', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(clear ? { clear: true } : { api_key: tomtomKey.trim() }),
      })
      const d = (await r.json()) as { ok: boolean; has_tomtom_key?: boolean }
      if (d.ok) {
        setHasTomtomKey(Boolean(d.has_tomtom_key))
        setTomtomKey('')
        notify(clear ? 'Ключ TomTom удалён (используется OSRM)' : 'Ключ TomTom сохранён — пробки активны!')
      }
    } catch {
      notify('Ошибка сохранения ключа пробок')
    }
  }

  const saveAdaptiveDisplay = async (overrideEnabled?: boolean) => {
    setAdBusy(true)
    const wantEn = overrideEnabled !== undefined ? overrideEnabled : adEnabled
    try {
      const r = await fetch('/api/adaptive_display', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          enabled: wantEn,
          night_start: adNightStart,
          night_end: adNightEnd,
          night_bri: adNightBri,
          day_bri: adDayBri,
          night_vol: adNightVol,
          day_vol: adDayVol,
        }),
      })
      const d = (await r.json()) as { ok: boolean }
      if (d.ok) {
        adDirtyRef.current = false
        setAdDirty(false)
        notify(wantEn ? 'Авто-яркость и громкость ВКЛЮЧЕНЫ!' : 'Авто-яркость и громкость ВЫКЛЮЧЕНЫ')
      } else {
        notify('Не удалось сохранить расписание')
      }
    } catch {
      notify('Ошибка сохранения расписания')
    } finally {
      setAdBusy(false)
    }
  }

  const launchApp = async (app: string) => {
    try {
      const r = await fetch('/api/live/pc/app', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ app }),
      })
      const d = (await r.json()) as { ok: boolean; error?: string }
      notify(d.ok ? `Запускаю ${app} на ПК` : `ПК недоступен: ${d.error || 'offline'}`)
    } catch {
      notify('Не удалось связаться с PC-агентом')
    }
  }

  const createProject = async () => {
    const n = projName.trim()
    if (!n) return
    try {
      const r = await fetch('/api/live/pc/project', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: n }),
      })
      const d = (await r.json()) as { ok: boolean; path?: string; error?: string }
      if (d.ok) {
        setProjName('')
        notify(`Папка создана: ${d.path}`)
      } else {
        notify(`Ошибка: ${d.error || 'ПК не в сети'}`)
      }
    } catch {
      notify('Не удалось связаться с PC-агентом')
    }
  }

  const co2 = hud?.climate?.co2 ?? null
  const co2Color = co2 == null ? '#8e8e93' : co2 < 800 ? '#22c55e' : co2 < 1200 ? '#eab308' : co2 < 1600 ? '#f97316' : '#ef4444'

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <div className="page-heading subpage-heading" style={{ marginBottom: 0 }}>
        <div>
          <div className="eyebrow">LIVE HUD · МАРШРУТЫ · КАМЕРА · PC-AGENT</div>
          <h1>Live-виджеты</h1>
          <p>Живые карточки датчиков, расчёт времени в пути, снимок с Frigate и управление компьютером (обновляется каждые 5 с).</p>
        </div>
        <button type="button" className="outline-button" onClick={() => void loadHud()} disabled={loading}>
          {loading ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}
          Обновить
        </button>
      </div>

      <div className="dashboard-grid">
        {/* Climate SCD41 */}
        <div className="panel" style={{ display: 'grid', gap: 10 }}>
          <div className="panel-title">
            <span className="panel-icon"><Wind size={15} /></span>
            <h2>Климат в комнате (SCD41)</h2>
          </div>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 18, flexWrap: 'wrap' }}>
            <div>
              <div style={{ fontSize: 32, fontWeight: 700, color: co2Color, lineHeight: 1 }}>
                {co2 != null ? Math.round(co2) : '—'} <span style={{ fontSize: 13, fontWeight: 500 }}>ppm</span>
              </div>
              <small style={{ color: '#86868b' }}>CO₂</small>
            </div>
            <div>
              <div style={{ fontSize: 22, fontWeight: 600 }}>
                {hud?.climate?.temp != null ? `${hud.climate.temp.toFixed(1)}°C` : '—'}
              </div>
              <small style={{ color: '#86868b' }}>Температура</small>
            </div>
            <div>
              <div style={{ fontSize: 22, fontWeight: 600 }}>
                {hud?.climate?.humidity != null ? `${Math.round(hud.climate.humidity)}%` : '—'}
              </div>
              <small style={{ color: '#86868b' }}>Влажность</small>
            </div>
          </div>
        </div>

        {/* Radar LD2410 */}
        <div className="panel" style={{ display: 'grid', gap: 10 }}>
          <div className="panel-title">
            <span className="panel-icon"><Radar size={15} /></span>
            <h2>Присутствие (HLK-LD2410)</h2>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
            <span
              style={{
                padding: '6px 12px',
                borderRadius: 999,
                fontSize: 13,
                fontWeight: 600,
                background: hud?.radar?.presence ? 'rgba(34,197,94,0.16)' : 'rgba(148,163,184,0.15)',
                color: hud?.radar?.presence ? '#22c55e' : '#86868b',
              }}
            >
              {hud?.radar?.motion ? 'Движение' : hud?.radar?.presence ? 'Есть присутствие' : 'Комната пуста'}
            </span>
            <span style={{ fontSize: 22, fontWeight: 600 }}>
              {hud?.radar?.presence && hud?.radar?.distance_cm != null ? `${Math.round(hud.radar.distance_cm)} см` : '—'}
            </span>
          </div>
          <small style={{ color: '#86868b' }}>Яркость экрана колонки: {hud?.display_brightness ?? 100}%</small>
        </div>

        {/* Weather */}
        <div className="panel" style={{ display: 'grid', gap: 8 }}>
          <div className="panel-title">
            <span className="panel-icon"><Thermometer size={15} /></span>
            <h2>Погода ({hud?.weather?.city || 'Москва'})</h2>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
            <Cloud size={28} color="#38bdf8" />
            <div style={{ fontSize: 30, fontWeight: 700 }}>
              {hud?.weather?.temp != null ? `${hud.weather.temp}°C` : '—'}
            </div>
            <span style={{ fontSize: 13, color: '#86868b' }}>{hud?.weather?.condition || ''}</span>
          </div>
        </div>

        {/* Travel Duration */}
        <div className="panel" style={{ display: 'grid', gap: 10 }}>
          <div className="panel-title">
            <span className="panel-icon"><Navigation size={15} /></span>
            <h2>Маршрут и время в пути</h2>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr auto', gap: 6, alignItems: 'center' }}>
            <input
              placeholder="Домашний адрес (откуда)"
              value={homeAddr}
              onChange={(e) => {
                setHomeAddr(e.target.value)
                addrDirtyRef.current = true
                setAddrDirty(true)
              }}
              style={{ padding: '6px 10px', borderRadius: 9, border: '1px solid rgba(148,163,184,0.22)', fontSize: 12.5, background: 'transparent' }}
            />
            <input
              placeholder="Рабочий адрес (необязат.)"
              value={workAddr}
              onChange={(e) => {
                setWorkAddr(e.target.value)
                addrDirtyRef.current = true
                setAddrDirty(true)
              }}
              style={{ padding: '6px 10px', borderRadius: 9, border: '1px solid rgba(148,163,184,0.22)', fontSize: 12.5, background: 'transparent' }}
            />
            <button
              type="button"
              className="outline-button"
              style={{ padding: '6px 10px', fontSize: 12 }}
              disabled={addrBusy}
              onClick={() => void saveAddresses()}
            >
              {addrBusy ? <LoaderCircle size={12} className="spin" /> : 'Сохранить'}
            </button>
          </div>
          <div className="skill-prompt" style={{ marginBottom: 0 }}>
            <input
              placeholder="Куда? (напр. работа, аэропорт, Тверская 1)"
              value={dest}
              onChange={(e) => setDest(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void checkTravel()}
            />
            <button type="button" onClick={() => setMode(mode === 'driving' ? 'walking' : 'driving')}>
              {mode === 'driving' ? 'Авто' : 'Пешком'}
            </button>
            <button type="button" onClick={() => void checkTravel()} disabled={travelBusy}>
              {travelBusy ? <LoaderCircle size={13} className="spin" /> : <MapPin size={13} />}
              Расчёт
            </button>
          </div>
          {travel && (
            <div style={{ fontSize: 13.5, fontWeight: 500, color: travel.ok ? 'inherit' : '#ef4444' }}>
              {travel.ok ? (
                <>
                  <strong>{travel.duration_text}</strong> · {travel.distance_km} км — {travel.destination}
                  {travel.source === 'tomtom' && (travel.traffic_delay_min || 0) > 0 && (
                    <span style={{ marginLeft: 8, color: '#f97316', fontSize: 12 }}>
                      (пробки +{travel.traffic_delay_min} мин)
                    </span>
                  )}
                  <span style={{ marginLeft: 8, color: '#86868b', fontSize: 11.5 }}>
                    [{travel.source === 'tomtom' ? 'TomTom Live' : 'OSRM'}]
                  </span>
                </>
              ) : (
                travel.error
              )}
            </div>
          )}
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginTop: 2 }}>
            <input
              type="password"
              placeholder={hasTomtomKey ? 'TomTom ключ задан (введите новый для замены)' : 'Ключ TomTom API (для пробок, необяз.)'}
              value={tomtomKey}
              onChange={(e) => setTomtomKey(e.target.value)}
              style={{ flex: 1, padding: '5px 9px', borderRadius: 8, border: '1px solid rgba(148,163,184,0.2)', fontSize: 11.5, background: 'transparent' }}
            />
            {tomtomKey.trim() && (
              <button type="button" className="outline-button" style={{ padding: '5px 9px', fontSize: 11.5 }} onClick={() => void saveTrafficKey(false)}>
                Сохранить ключ
              </button>
            )}
            {hasTomtomKey && (
              <button type="button" className="outline-button" style={{ padding: '5px 9px', fontSize: 11.5 }} onClick={() => void saveTrafficKey(true)}>
                Сброс
              </button>
            )}
          </div>
        </div>

        {/* Adaptive Display Brightness & Volume Schedule */}
        <div className="panel" style={{ display: 'grid', gap: 10 }}>
          <div className="panel-head" style={{ marginBottom: 0 }}>
            <div className="panel-title">
              <span className="panel-icon"><RefreshCw size={15} /></span>
              <h2>Авто-яркость и громкость</h2>
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={adEnabled}
                onChange={(e) => {
                  const nxt = e.target.checked
                  setAdEnabled(nxt)
                  adDirtyRef.current = true
                  setAdDirty(true)
                  void saveAdaptiveDisplay(nxt)
                }}
              />
              {adEnabled ? 'Включено' : 'Выключено'}
            </label>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, fontSize: 12 }}>
            <label style={{ display: 'grid', gap: 3 }}>
              Ночь с
              <input
                type="time"
                value={adNightStart}
                onChange={(e) => {
                  setAdNightStart(e.target.value)
                  adDirtyRef.current = true
                  setAdDirty(true)
                }}
                style={{ padding: '5px 8px', borderRadius: 8, border: '1px solid rgba(148,163,184,0.2)', background: 'transparent' }}
              />
            </label>
            <label style={{ display: 'grid', gap: 3 }}>
              До (утро)
              <input
                type="time"
                value={adNightEnd}
                onChange={(e) => {
                  setAdNightEnd(e.target.value)
                  adDirtyRef.current = true
                  setAdDirty(true)
                }}
                style={{ padding: '5px 8px', borderRadius: 8, border: '1px solid rgba(148,163,184,0.2)', background: 'transparent' }}
              />
            </label>
            <label style={{ display: 'grid', gap: 3 }}>
              Экран ночью: <b>{adNightBri}%</b>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={adNightBri}
                onChange={(e) => {
                  setAdNightBri(Number(e.target.value))
                  adDirtyRef.current = true
                  setAdDirty(true)
                }}
              />
            </label>
            <label style={{ display: 'grid', gap: 3 }}>
              Экран днём: <b>{adDayBri}%</b>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={adDayBri}
                onChange={(e) => {
                  setAdDayBri(Number(e.target.value))
                  adDirtyRef.current = true
                  setAdDirty(true)
                }}
              />
            </label>
            <label style={{ display: 'grid', gap: 3 }}>
              Громкость ночью: <b>{adNightVol}%</b>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={adNightVol}
                onChange={(e) => {
                  setAdNightVol(Number(e.target.value))
                  adDirtyRef.current = true
                  setAdDirty(true)
                }}
              />
            </label>
            <label style={{ display: 'grid', gap: 3 }}>
              Громкость днём: <b>{adDayVol}%</b>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={adDayVol}
                onChange={(e) => {
                  setAdDayVol(Number(e.target.value))
                  adDirtyRef.current = true
                  setAdDirty(true)
                }}
              />
            </label>
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <button
              type="button"
              className="primary-button"
              style={{ padding: '6px 14px', fontSize: 12.5 }}
              disabled={adBusy}
              onClick={() => void saveAdaptiveDisplay()}
            >
              {adBusy ? <LoaderCircle size={12} className="spin" /> : 'Сохранить расписание'}
            </button>
          </div>
        </div>

        {/* Frigate Snapshot */}
        <div className="panel" style={{ display: 'grid', gap: 10 }}>
          <div className="panel-head" style={{ marginBottom: 0 }}>
            <div className="panel-title">
              <span className="panel-icon"><Camera size={15} /></span>
              <h2>Камера Frigate (по запросу)</h2>
            </div>
            <button
              type="button"
              className="outline-button"
              onClick={() => {
                setCamVisible(true)
                setCamKey((k) => k + 1)
              }}
            >
              <RefreshCw size={12} /> {camVisible ? 'Обновить кадр' : 'Показать кадр'}
            </button>
          </div>
          {camVisible ? (
            <img
              src={`/api/live/snapshot?k=${camKey}`}
              alt="Frigate snapshot"
              style={{ width: '100%', borderRadius: 12, maxHeight: 240, objectFit: 'cover', background: '#000' }}
            />
          ) : (
            <p style={{ margin: 0, fontSize: 12.5, color: '#86868b' }}>
              Приватный режим: кадр запрашивается только по нажатию кнопки.
            </p>
          )}
        </div>

        {/* PC Agent */}
        <div className="panel" style={{ display: 'grid', gap: 10 }}>
          <div className="panel-head" style={{ marginBottom: 0 }}>
            <div className="panel-title">
              <span className="panel-icon"><Monitor size={15} /></span>
              <h2>Компьютер (PC-агент)</h2>
            </div>
            <span
              style={{
                fontSize: 11.5,
                fontWeight: 600,
                padding: '3px 9px',
                borderRadius: 999,
                background: hud?.pc?.ok ? 'rgba(34,197,94,0.16)' : 'rgba(148,163,184,0.15)',
                color: hud?.pc?.ok ? '#22c55e' : '#86868b',
              }}
            >
              {hud?.pc?.ok ? `В сети (${hud.pc.hostname})` : 'Офлайн'}
            </span>
          </div>
          {hud?.pc?.ok ? (
            <div style={{ display: 'flex', gap: 14, fontSize: 13 }}>
              <span><Cpu size={12} /> CPU: <b>{hud.pc.cpu_pct ?? '—'}%</b></span>
              <span>RAM: <b>{hud.pc.ram_pct ?? '—'}%</b></span>
              <span>Диск: <b>{hud.pc.disk_free_gb ?? '—'} ГБ</b></span>
            </div>
          ) : (
            <small style={{ color: '#86868b' }}>
              Запустите <code>pc-agent/pc_agent.py</code> на ПК (с <code>PC_AGENT_TOKEN</code>) и укажите URL в настройках.
            </small>
          )}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {([['chrome', 'Chrome'], ['notepad', 'Блокнот'], ['calc', 'Калькулятор'], ['explorer', 'Проводник'], ['vscode', 'VS Code']] as const).map(([k, lbl]) => (
              <button key={k} type="button" className="outline-button" onClick={() => void launchApp(k)}>
                {lbl}
              </button>
            ))}
          </div>
          <div className="skill-prompt" style={{ marginBottom: 0 }}>
            <input
              placeholder="Новая папка проекта (напр. my_bot)"
              value={projName}
              onChange={(e) => setProjName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void createProject()}
            />
            <button type="button" onClick={() => void createProject()}>
              <FolderPlus size={13} /> Создать
            </button>
          </div>
        </div>
      </div>

      {/* Live Dialogue Stream */}
      <div className="panel" style={{ display: 'grid', gap: 8 }}>
        <div className="panel-title">
          <span className="panel-icon"><MessageSquare size={15} /></span>
          <h2>Живая лента диалогов</h2>
        </div>
        {!hud?.turns?.length ? (
          <p style={{ margin: 0, fontSize: 13, color: '#86868b' }}>Пока нет свежих реплик.</p>
        ) : (
          hud.turns.slice(-6).map((t, i) => (
            <div key={i} className="skill-row" style={{ paddingBlock: 8 }}>
              <strong style={{ minWidth: 72, color: t.role === 'user' ? '#38bdf8' : '#22c55e', fontSize: 12 }}>
                {t.role === 'user' ? 'Вы' : 'Джарвис'}
              </strong>
              <span style={{ flex: 1, fontSize: 13 }}>{t.text}</span>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
