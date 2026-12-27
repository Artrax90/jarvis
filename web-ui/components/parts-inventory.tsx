'use client'

import React, { useCallback, useEffect, useState } from 'react'
import { LoaderCircle, MapPin, Minus, Package, Plus, RefreshCw, Search, Trash2 } from 'lucide-react'

type PartItem = {
  id: number
  name: string
  category: string
  qty: number
  location: string
  status: 'stock' | 'ordered' | 'used' | string
  notes: string
  updated_at?: string
}

const STATUS_META: Record<string, { label: string; bg: string; color: string }> = {
  stock: { label: 'В наличии', bg: 'rgba(34,197,94,0.16)', color: '#16a34a' },
  ordered: { label: 'Едет', bg: 'rgba(245,158,11,0.16)', color: '#d97706' },
  used: { label: 'Израсходовано', bg: 'rgba(148,163,184,0.16)', color: '#64748b' },
}

export function PartsInventory({ notify }: { notify: (msg: string) => void }) {
  const [items, setItems] = useState<PartItem[]>([])
  const [filter, setFilter] = useState<'all' | 'stock' | 'ordered' | 'used'>('all')
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)

  const [name, setName] = useState('')
  const [qty, setQty] = useState(1)
  const [category, setCategory] = useState('электроника')
  const [location, setLocation] = useState('')
  const [status, setStatus] = useState<'stock' | 'ordered' | 'used'>('stock')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const qs = new URLSearchParams()
      if (filter !== 'all') qs.set('status', filter)
      if (query.trim()) qs.set('q', query.trim())
      const r = await fetch(`/api/inventory?${qs.toString()}`, { credentials: 'include' })
      if (r.ok) {
        const d = (await r.json()) as { items?: PartItem[] }
        setItems(d.items || [])
      }
    } finally {
      setLoading(false)
    }
  }, [filter, query])

  useEffect(() => {
    void load()
  }, [load])

  const addItem = async () => {
    if (name.trim().length < 2 || busy) return
    setBusy(true)
    try {
      const r = await fetch('/api/inventory', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name.trim(), qty, category, location: location.trim(), status }),
      })
      const d = (await r.json()) as { ok: boolean; items?: PartItem[] }
      if (d.ok) {
        setName('')
        setQty(1)
        setLocation('')
        if (d.items) setItems(d.items)
        else void load()
        notify('Деталь добавлена на склад')
      }
    } finally {
      setBusy(false)
    }
  }

  const adjQty = async (id: number, delta: number) => {
    const r = await fetch(`/api/inventory/${id}/qty`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ delta }),
    })
    const d = (await r.json()) as { ok: boolean; items?: PartItem[] }
    if (d.ok && d.items) setItems(d.items)
  }

  const toggleStatus = async (item: PartItem) => {
    const next = item.status === 'ordered' ? 'stock' : item.status === 'stock' ? 'used' : 'stock'
    const r = await fetch(`/api/inventory/${item.id}`, {
      method: 'PUT',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: next }),
    })
    const d = (await r.json()) as { ok: boolean; items?: PartItem[] }
    if (d.ok) {
      if (d.items) setItems(d.items)
      notify(`Статус обновлён: ${STATUS_META[next]?.label}`)
    }
  }

  const delItem = async (id: number) => {
    const r = await fetch(`/api/inventory/${id}`, { method: 'DELETE', credentials: 'include' })
    const d = (await r.json()) as { ok: boolean; items?: PartItem[] }
    if (d.ok && d.items) setItems(d.items)
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <div className="page-heading subpage-heading" style={{ marginBottom: 0 }}>
        <div>
          <div className="eyebrow">СКЛАД ДЕТАЛЕЙ И ЗАКАЗОВ · ГОЛОСОВОЙ УЧЁТ</div>
          <h1>Склад деталей</h1>
          <p>
            Управляй запасами электроники и заказами с AliExpress. Голосом: «запиши в инвентарь: 2 платы ES8311 в синюю коробку», «что едет в заказах?», «где лежат датчики?».
          </p>
        </div>
        <button type="button" className="outline-button" onClick={() => void load()} disabled={loading}>
          {loading ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />} Обновить
        </button>
      </div>

      {/* Add part form */}
      <div className="panel" style={{ display: 'grid', gap: 10 }}>
        <div className="panel-title">
          <span className="panel-icon"><Plus size={15} /></span>
          <h2>Добавить деталь / заказ</h2>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '2fr 80px 1fr 1fr 140px auto', gap: 8, alignItems: 'center' }}>
          <input
            placeholder="Название (напр. ES8311 + ES7210)"
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && void addItem()}
            style={{ padding: '7px 10px', borderRadius: 9, border: '1px solid rgba(148,163,184,0.22)', fontSize: 13 }}
          />
          <input
            type="number"
            min={0}
            value={qty}
            onChange={(e) => setQty(Math.max(0, Number(e.target.value) || 0))}
            title="Количество"
            style={{ padding: '7px 8px', borderRadius: 9, border: '1px solid rgba(148,163,184,0.22)', fontSize: 13 }}
          />
          <input
            placeholder="Категория (датчики...)"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            style={{ padding: '7px 10px', borderRadius: 9, border: '1px solid rgba(148,163,184,0.22)', fontSize: 13 }}
          />
          <input
            placeholder="Где лежит (синяя коробка)"
            value={location}
            onChange={(e) => setLocation(e.target.value)}
            style={{ padding: '7px 10px', borderRadius: 9, border: '1px solid rgba(148,163,184,0.22)', fontSize: 13 }}
          />
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value as 'stock' | 'ordered' | 'used')}
            style={{ padding: '7px 8px', borderRadius: 9, border: '1px solid rgba(148,163,184,0.22)', fontSize: 13 }}
          >
            <option value="stock">В наличии</option>
            <option value="ordered">Едет (заказ)</option>
            <option value="used">Израсходовано</option>
          </select>
          <button type="button" className="primary-button" style={{ padding: '7px 14px', fontSize: 13 }} disabled={busy} onClick={() => void addItem()}>
            <Plus size={13} /> Добавить
          </button>
        </div>
      </div>

      {/* Filters + List */}
      <div className="panel" style={{ display: 'grid', gap: 12 }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {([
              ['all', 'Все'],
              ['stock', 'В наличии'],
              ['ordered', 'Едет'],
              ['used', 'Израсходовано'],
            ] as const).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                className={filter === k ? 'primary-button' : 'outline-button'}
                style={{ padding: '4px 11px', fontSize: 12 }}
                onClick={() => setFilter(k)}
              >
                {lbl}
              </button>
            ))}
          </div>
          <div className="search-box" style={{ minWidth: 220 }}>
            <Search size={13} />
            <input placeholder="Поиск по деталям или месту…" value={query} onChange={(e) => setQuery(e.target.value)} />
          </div>
        </div>

        {items.length === 0 ? (
          <p style={{ margin: 0, fontSize: 13, color: '#86868b' }}>
            Пока пусто. Добавьте первую деталь сверху или скажите Джарвису: «заказал кольцо 48 светодиодов».
          </p>
        ) : (
          items.map((it) => {
            const meta = STATUS_META[it.status] || STATUS_META.stock
            return (
              <div className="skill-row" key={it.id} style={{ paddingBlock: 10 }}>
                <span className="skill-glyph">
                  <Package size={16} />
                </span>
                <div style={{ minWidth: 0 }}>
                  <strong>
                    {it.name}{' '}
                    <span
                      onClick={() => void toggleStatus(it)}
                      title="Нажмите, чтобы сменить статус"
                      style={{
                        cursor: 'pointer',
                        marginLeft: 6,
                        padding: '2px 8px',
                        borderRadius: 999,
                        fontSize: 11,
                        fontWeight: 600,
                        background: meta.bg,
                        color: meta.color,
                      }}
                    >
                      {meta.label}
                    </span>
                  </strong>
                  <small>
                    {it.category}
                    {it.location ? (
                      <>
                        {' · '}
                        <MapPin size={10} style={{ display: 'inline', verticalAlign: 'middle' }} /> {it.location}
                      </>
                    ) : null}
                  </small>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <button type="button" className="outline-button" style={{ padding: '3px 7px' }} onClick={() => void adjQty(it.id, -1)}>
                    <Minus size={12} />
                  </button>
                  <strong style={{ minWidth: 36, textAlign: 'center', fontSize: 13.5 }}>{it.qty}</strong>
                  <button type="button" className="outline-button" style={{ padding: '3px 7px' }} onClick={() => void adjQty(it.id, 1)}>
                    <Plus size={12} />
                  </button>
                </div>
                <button type="button" className="remove-skill" onClick={() => void delItem(it.id)}>
                  <Trash2 size={14} />
                </button>
              </div>
            )
          })
        )}
      </div>
    </div>
  )
}
