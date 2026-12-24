'use client';

import React, { useEffect, useMemo, useState } from 'react';
import * as d3 from 'd3';
import { chartColors } from '../../lib/chartTheme';
import { useTheme } from '../../context/ThemeContext';

type ScoreKey = 'fire' | 'he_dpm' | 'ap_dpm' | 'alpha' | 'torpedo' | 'secondary';

interface ShipRow {
    ship_id: number;
    name: string;
    type: string;
    tier: number;
    nation: string;
    premium: boolean;
    hull: string;
    // Gun fields are null for ships without a main battery.
    caliber: number | null;
    barrels: number | null;
    reload: number | null;
    hp: number;
    range: number | null;
    disp_excess: number | null;
    primary: string;
    secondary: string | null;
    tags: string[];
    ap_only: boolean;
    pct: Partial<Record<ScoreKey, number | null>>;
    idx: Partial<Record<ScoreKey, number | null>>;
    clones: string[];
    // Top-configuration extras from the game client (GameParams); null when
    // the data file was built without --gameparams.
    gp: {
        sigma: number | null;
        flight_12km: number | null;
        conceal: number | null;
        conceal_smoke_fire: number | null;
        speed: number | null;
        rudder: number | null;
        radar_km: number | null;
        hydro_km: number | null;
        smoke: boolean;
        torp_range: number | null;
        wg_archetype: string | null;
    } | null;
}

interface HullDef { key: string; label: string; title: string }
interface TypeBlock { hulls: HullDef[]; modes: string[]; rows: ShipRow[] }
interface ShipAxes { types: Record<string, TypeBlock> }

const TYPE_ORDER = ['Destroyer', 'Cruiser', 'Battleship', 'AirCarrier', 'Submarine'];
const TYPE_NAME: Record<string, string> = {
    Destroyer: 'Destroyers', Cruiser: 'Cruisers', Battleship: 'Battleships', AirCarrier: 'Carriers', Submarine: 'Submarines',
};
const DEFAULT_TYPE = 'Cruiser';
// Opening view per type: the pair of measures that best separates its playstyles.
const DEFAULT_AXES: Record<string, [string, string]> = {
    Destroyer: ['conceal', 'torpedo'],
    Cruiser: ['flight', 'fire'],
    Battleship: ['flight', 'alpha'],
    AirCarrier: ['conceal', 'speed'],
    Submarine: ['conceal', 'torpedo'],
};

// A measure is null when the ship has no such thing (a carrier has no shell
// flight time); null is never plotted as zero.
const num = (v: number | null | undefined): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

// Every plottable measure. `idx` measures are tier-adjusted (1.0 = the median
// ship of that type and tier), so tiers can share one plot without power creep.
const MEASURES: { key: string; label: string; unit: string; get: (s: ShipRow) => number | null }[] = [
    { key: 'fire', label: 'Fires per minute', unit: '× tier median', get: (s) => num(s.idx?.fire) },
    { key: 'he_dpm', label: 'HE DPM', unit: '× tier median', get: (s) => num(s.idx?.he_dpm) },
    { key: 'ap_dpm', label: 'AP DPM', unit: '× tier median', get: (s) => num(s.idx?.ap_dpm) },
    { key: 'alpha', label: 'Salvo weight', unit: '× tier median', get: (s) => num(s.idx?.alpha) },
    { key: 'torpedo', label: 'Torpedo threat', unit: '× tier median', get: (s) => num(s.idx?.torpedo) },
    { key: 'secondary', label: 'Secondary battery', unit: '× tier median', get: (s) => num(s.idx?.secondary) },
    { key: 'flight', label: 'Shell flight time to 12 km', unit: 's', get: (s) => num(s.gp?.flight_12km) },
    { key: 'conceal', label: 'Concealment', unit: 'km', get: (s) => num(s.gp?.conceal) },
    {
        key: 'gap', label: 'Gun range beyond concealment', unit: 'km',
        get: (s) => {
            const r = num(s.range);
            const k = num(s.gp?.conceal);
            return r === null || k === null ? null : r - k;
        },
    },
    { key: 'smoke_fire', label: 'Detection when firing in smoke', unit: 'km', get: (s) => num(s.gp?.conceal_smoke_fire) },
    { key: 'radar', label: 'Radar range (0 = none)', unit: 'km', get: (s) => s.gp?.radar_km ?? 0 },
    { key: 'sigma', label: 'Sigma', unit: '', get: (s) => num(s.gp?.sigma) },
    { key: 'speed', label: 'Top speed', unit: 'kn', get: (s) => num(s.gp?.speed) },
    { key: 'rudder', label: 'Rudder shift', unit: 's', get: (s) => num(s.gp?.rudder) },
    { key: 'torp_range', label: 'Torpedo range (0 = none)', unit: 'km', get: (s) => s.gp?.torp_range ?? 0 },
    { key: 'reload', label: 'Reload', unit: 's', get: (s) => num(s.reload) },
    { key: 'caliber', label: 'Caliber', unit: 'mm', get: (s) => num(s.caliber) },
    { key: 'range', label: 'Gun range', unit: 'km', get: (s) => num(s.range) },
    { key: 'hp', label: 'Hit points', unit: '', get: (s) => num(s.hp) },
    { key: 'disp_excess', label: 'Dispersion above class formula', unit: 'm', get: (s) => num(s.disp_excess) },
];

const MODE_LABEL: Record<string, string> = {
    fire: 'Fire',
    he_dpm: 'HE DPM',
    ap_dpm: 'AP DPM',
    alpha: 'Alpha',
    torpedo: 'Torpedoes',
    secondary: 'Secondaries',
    generalist: 'No standout mode',
};
const modeLabel = (m: string): string => MODE_LABEL[m] ?? m;

// Categorical slots in fixed order (validated light and dark against the chart
// surface). Colour follows the category, never its rank in the current filter.
const SLOTS = {
    light: ['#257de0', '#f47230', '#00b894', '#f2a600'],
    dark: ['#338ced', '#e76624', '#00a888', '#d28e05'],
};
const NEUTRAL = { light: '#94a3b8', dark: '#6e7681' };

type ColorBy = 'primary' | 'utility' | 'wg';
// WG's own role label, e.g. `CA_Spammer` or `DD_TorpedoBoat` -> `WG: Torpedo Boat`.
const wgLabel = (raw: string): string => {
    const tail = raw.includes('_') ? raw.slice(raw.indexOf('_') + 1) : raw;
    return `WG: ${tail.replace(/_/g, ' ').replace(/([a-z0-9])([A-Z])/g, '$1 $2')}`;
};
const utilityOf = (s: ShipRow): number => {
    const radar = Boolean(s.gp?.radar_km);
    const smoke = Boolean(s.gp?.smoke);
    return radar && smoke ? 2 : radar ? 0 : smoke ? 1 : -1;
};
const TIERS = [5, 6, 7, 8, 9, 10, 11];
const NO_ROWS: ShipRow[] = [];
const NO_HULLS: HullDef[] = [];
const NO_MODES: string[] = [];
const W = 800;
const H = 520;
const M = { top: 16, right: 24, bottom: 44, left: 52 };
const R = 5;

// Indices are small decimals (0.5, 1.5); SI notation would print 0.5 as `500m`.
const tick = (v: number): string => (Math.abs(v) >= 10000 ? d3.format('~s')(v) : d3.format('~g')(v));

const fmt = (v: number | null, unit: string): string => {
    if (v === null) return 'n/a';
    if (unit === '× tier median') return `${v.toFixed(2)}×`;
    if (unit === '') return Number.isInteger(v) || Math.abs(v) >= 100 ? d3.format(',')(Math.round(v)) : v.toFixed(2);
    return `${Number.isInteger(v) ? v : v.toFixed(1)} ${unit}`;
};

interface Pt { s: ShipRow; xv: number; yv: number }

export default function PlaystyleScatter() {
    const { theme } = useTheme();
    const c = chartColors[theme];
    const [data, setData] = useState<ShipAxes | null>(null);
    const [missing, setMissing] = useState(false);
    const [typeSel, setTypeSel] = useState(DEFAULT_TYPE);
    const [xKey, setXKey] = useState('flight');
    const [yKey, setYKey] = useState('fire');
    const [colorBy, setColorBy] = useState<ColorBy>('primary');
    const [tiers, setTiers] = useState<number[]>([8, 9, 10]);
    // null = every hull class of the selected type.
    const [hullSel, setHullSel] = useState<string[] | null>(null);
    const [hover, setHover] = useState<ShipRow | null>(null);

    useEffect(() => {
        let live = true;
        // A static file outside /api/, so the shared fetch layer does not apply.
        fetch('/lab/ship_axes.json')
            .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
            .then((d: ShipAxes) => {
                if (!live) return;
                if (d && d.types && Object.keys(d.types).length > 0) setData(d);
                else setMissing(true);
            })
            .catch(() => { if (live) setMissing(true); });
        return () => { live = false; };
    }, []);

    const typeKeys = useMemo(() => TYPE_ORDER.filter((t) => data?.types[t]), [data]);
    // The data file may not hold every type yet; show the first one present.
    const type = typeKeys.includes(typeSel) ? typeSel : typeKeys[0] ?? DEFAULT_TYPE;
    const block = data?.types[type];
    const rows = block?.rows ?? NO_ROWS;
    const hullDefs = block?.hulls ?? NO_HULLS;
    const modes = block?.modes ?? NO_MODES;
    const typeName = TYPE_NAME[type] ?? type;
    const hulls = useMemo(() => {
        const all = hullDefs.map((h) => h.key);
        const picked = hullSel ? all.filter((k) => hullSel.includes(k)) : all;
        return picked.length > 0 ? picked : all;
    }, [hullDefs, hullSel]);

    // Measures that at least one ship of this type has a value for.
    const available = useMemo(
        () => new Set(MEASURES.filter((m) => rows.some((s) => m.get(s) !== null)).map((m) => m.key)),
        [rows],
    );
    const wgRoles = useMemo(
        () => Array.from(new Set(rows.map((s) => s.gp?.wg_archetype).filter((r): r is string => Boolean(r) && r !== 'Undefined'))).sort(),
        [rows],
    );

    const xM = MEASURES.find((m) => m.key === xKey)!;
    const yM = MEASURES.find((m) => m.key === yKey)!;

    const colorOf = (s: ShipRow): string => {
        const slots = SLOTS[theme];
        const i = colorBy === 'utility'
            ? utilityOf(s)
            : colorBy === 'wg'
                ? wgRoles.indexOf(s.gp?.wg_archetype ?? '')
                : modes.indexOf(s.primary);
        return i < 0 || i >= slots.length ? NEUTRAL[theme] : slots[i];
    };

    const visible = useMemo(
        () => rows.filter((s) => tiers.includes(s.tier) && hulls.includes(s.hull)),
        [rows, tiers, hulls],
    );
    // Ships lacking either selected measure are left out, never drawn at zero.
    const plotted = useMemo(() => {
        const out: Pt[] = [];
        for (const s of visible) {
            const xv = xM.get(s);
            const yv = yM.get(s);
            if (xv !== null && yv !== null) out.push({ s, xv, yv });
        }
        return out;
    }, [visible, xM, yM]);

    const { x, y } = useMemo(() => {
        const pad = (vals: number[]): [number, number] => {
            if (vals.length === 0) return [0, 1];
            const [lo, hi] = d3.extent(vals) as [number, number];
            const span = hi - lo || 1;
            return [lo - span * 0.04, hi + span * 0.06];
        };
        return {
            x: d3.scaleLinear().domain(pad(plotted.map((p) => p.xv))).range([M.left, W - M.right]).nice(),
            y: d3.scaleLinear().domain(pad(plotted.map((p) => p.yv))).range([H - M.bottom, M.top]).nice(),
        };
    }, [plotted]);

    // Direct labels: the outliers of the current
    // view, placed greedily so no two labels overlap. Never one per point.
    const labels = useMemo(() => {
        if (plotted.length === 0) return [];
        const cx = d3.mean(plotted, (p: Pt) => p.xv) ?? 0;
        const cy = d3.mean(plotted, (p: Pt) => p.yv) ?? 0;
        const sx = d3.deviation(plotted, (p: Pt) => p.xv) || 1;
        const sy = d3.deviation(plotted, (p: Pt) => p.yv) || 1;
        const far = (p: Pt) => Math.hypot((p.xv - cx) / sx, (p.yv - cy) / sy);
        const ranked = [...plotted].sort((a, b) => far(b) - far(a));
        const placed: { s: ShipRow; lx: number; ly: number; w: number }[] = [];
        for (const p of ranked) {
            if (placed.length >= 22) break;
            const w = p.s.name.length * 6.2 + 4;
            const px = x(p.xv);
            const lx = px + R + 4 + w > W - M.right ? px - R - 4 - w : px + R + 4;
            const ly = y(p.yv) + 4;
            const clash = placed.some((q) => lx < q.lx + q.w && lx + w > q.lx && Math.abs(ly - q.ly) < 13);
            if (!clash) placed.push({ s: p.s, lx, ly, w });
        }
        return placed;
    }, [plotted, x, y]);

    if (missing) {
        return (
            <p className="text-sm text-[var(--text-secondary)]">
                No data file. Run <code>scripts/explore/fetch_wg_ship_profiles.py</code>, then{' '}
                <code>scripts/explore/playstyle_axes.py SHIPS.json --json client/public/lab/ship_axes.json</code>.
            </p>
        );
    }
    if (!data) return <p className="text-sm text-[var(--text-secondary)]">Loading…</p>;

    const legend: { label: string; color: string }[] = colorBy === 'utility'
            ? [
                { label: 'Radar', color: SLOTS[theme][0] },
                { label: 'Smoke', color: SLOTS[theme][1] },
                { label: 'Radar and smoke', color: SLOTS[theme][2] },
                { label: 'Neither', color: NEUTRAL[theme] },
            ]
            : colorBy === 'wg'
                ? [
                    ...wgRoles.slice(0, SLOTS[theme].length).map((r, i) => ({ label: wgLabel(r), color: SLOTS[theme][i] })),
                    { label: wgRoles.length > SLOTS[theme].length ? 'WG: other or undefined' : 'WG: undefined', color: NEUTRAL[theme] },
                ]
                : [
                    ...modes.slice(0, SLOTS[theme].length).map((m, i) => ({ label: modeLabel(m), color: SLOTS[theme][i] })),
                    { label: MODE_LABEL.generalist, color: NEUTRAL[theme] },
                ];

    const selectCls = 'rounded border border-[var(--border)] bg-[var(--bg-surface)] px-2 py-1 text-sm text-[var(--text-primary)]';
    const toggleTier = (t: number) => setTiers((cur) => (
        cur.includes(t) ? (cur.length > 1 ? cur.filter((v) => v !== t) : cur) : [...cur, t].sort((a, b) => a - b)
    ));
    const toggleHull = (h: string) => setHullSel(
        hulls.includes(h) ? (hulls.length > 1 ? hulls.filter((v) => v !== h) : hulls) : [...hulls, h],
    );
    const pickType = (t: string) => {
        if (t === type) return;
        setTypeSel(t);
        const [dx, dy] = DEFAULT_AXES[t] ?? DEFAULT_AXES[DEFAULT_TYPE];
        setXKey(dx);
        setYKey(dy);
        setHullSel(null);
        setHover(null);
    };
    const pillCls = (on: boolean) => `rounded border px-2 py-0.5 text-sm ${on
        ? 'border-[var(--accent-mid)] bg-[var(--accent-faint)] text-[var(--text-primary)]'
        : 'border-[var(--border)] text-[var(--text-secondary)]'}`;
    const hullTitle = (k: string) => hullDefs.find((h) => h.key === k)?.title ?? k;
    const hullShort = (k: string) => hullDefs.find((h) => h.key === k)?.label ?? k;
    // The selected measure stays listed even when this type lacks it, so the
    // select never shows a value it does not hold.
    const optionsFor = (cur: string) => MEASURES.filter((m) => available.has(m.key) || m.key === cur);
    const lacking = [xM, yM].filter((m, i, a) => !available.has(m.key) && a.indexOf(m) === i);
    const notPlotted = visible.length - plotted.length;
    // Name only the measure(s) that actually cost a ship its place on the plot.
    const lackText = [xM, yM]
        .filter((m, i, arr) => arr.indexOf(m) === i && visible.some((s) => m.get(s) === null))
        .map((m) => m.label)
        .join(' or ');
    const table = [...plotted].sort((a, b) => b.yv - a.yv);
    const hoverPt = hover ? plotted.find((p) => p.s.ship_id === hover.ship_id) : undefined;
    const tip = hoverPt && { px: x(hoverPt.xv), py: y(hoverPt.yv) };
    const emptyMsg = plotted.length > 0
        ? null
        : lacking.length > 0
            ? `No ships of this type have this measure: ${lacking.map((m) => m.label).join(', ')}`
            : 'No ships match the current filters';

    return (
        <section className="flex flex-col gap-3">
            <div>
                <h1 className="text-lg font-semibold text-[var(--text-primary)]">Battleships Stat Lab</h1>
                <p className="text-sm text-[var(--text-secondary)]">
                    {visible.length} of {rows.length} {typeName.toLowerCase()}
                    {notPlotted > 0 ? ` (${notPlotted} not plotted: no value for ${lackText})` : ''}. Top configuration
                    from the game client where available; armor layout and turret firing arcs are not yet included.
                    Damage measures are relative to the median ship of the same type and tier.
                </p>
            </div>

            <div className="flex flex-wrap items-center gap-1 text-sm text-[var(--text-secondary)]" role="group" aria-label="Ship type">
                {typeKeys.map((t) => (
                    <button
                        key={t}
                        type="button"
                        aria-pressed={t === type}
                        onClick={() => pickType(t)}
                        className={pillCls(t === type)}
                    >{TYPE_NAME[t] ?? t}</button>
                ))}
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-[var(--text-secondary)]">
                <label className="flex items-center gap-1">X
                    <select className={selectCls} value={xKey} onChange={(e) => setXKey(e.target.value)}>
                        {optionsFor(xKey).map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
                    </select>
                </label>
                <label className="flex items-center gap-1">Y
                    <select className={selectCls} value={yKey} onChange={(e) => setYKey(e.target.value)}>
                        {optionsFor(yKey).map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
                    </select>
                </label>
                <label className="flex items-center gap-1">Colour
                    <select className={selectCls} value={colorBy} onChange={(e) => setColorBy(e.target.value as ColorBy)}>
                        <option value="primary">Primary damage mode</option>
                        <option value="utility">Radar and smoke</option>
                        <option value="wg">WG role label</option>
                    </select>
                </label>
                <span className="flex items-center gap-1">Tier
                    {TIERS.map((t) => (
                        <button
                            key={t}
                            type="button"
                            aria-pressed={tiers.includes(t)}
                            onClick={() => toggleTier(t)}
                            className={pillCls(tiers.includes(t))}
                        >{t}</button>
                    ))}
                </span>
                {hullDefs.length > 1 && (
                    <span className="flex items-center gap-1">Hull
                        {hullDefs.map((h) => (
                            <button
                                key={h.key}
                                type="button"
                                aria-pressed={hulls.includes(h.key)}
                                title={h.title}
                                onClick={() => toggleHull(h.key)}
                                className={pillCls(hulls.includes(h.key))}
                            >{h.label}</button>
                        ))}
                    </span>
                )}
            </div>

            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--text-secondary)]">
                {legend.map((l) => (
                    <span key={l.label} className="flex items-center gap-1.5">
                        <svg width="12" height="12" aria-hidden="true">
                            <circle cx="6" cy="6" r="4.5" fill={l.color} />
                        </svg>
                        {l.label}
                    </span>
                ))}
            </div>

            <div className="relative">
                <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={`${yM.label} against ${xM.label} for ${plotted.length} ${typeName.toLowerCase()}`}>
                    <rect x={0} y={0} width={W} height={H} fill={c.chartBg} />
                    {x.ticks(8).map((t: number) => (
                        <g key={`x${t}`}>
                            <line x1={x(t)} x2={x(t)} y1={M.top} y2={H - M.bottom} stroke={c.gridLine} />
                            <text x={x(t)} y={H - M.bottom + 16} textAnchor="middle" fontSize={11} fill={c.axisText}>{tick(t)}</text>
                        </g>
                    ))}
                    {y.ticks(6).map((t: number) => (
                        <g key={`y${t}`}>
                            <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} stroke={c.gridLine} />
                            <text x={M.left - 8} y={y(t) + 4} textAnchor="end" fontSize={11} fill={c.axisText}>{tick(t)}</text>
                        </g>
                    ))}
                    <text x={(M.left + W - M.right) / 2} y={H - 8} textAnchor="middle" fontSize={12} fill={c.axisText}>
                        {xM.label}{xM.unit ? ` (${xM.unit})` : ''}
                    </text>
                    <text transform={`translate(14 ${(M.top + H - M.bottom) / 2}) rotate(-90)`} textAnchor="middle" fontSize={12} fill={c.axisText}>
                        {yM.label}{yM.unit ? ` (${yM.unit})` : ''}
                    </text>

                    {emptyMsg && (
                        <text x={(M.left + W - M.right) / 2} y={(M.top + H - M.bottom) / 2} textAnchor="middle" fontSize={13} fill={c.axisText}>
                            {emptyMsg}
                        </text>
                    )}
                    {plotted.map(({ s, xv, yv }) => {
                        const col = colorOf(s);
                        return (
                            <circle
                                key={s.ship_id}
                                cx={x(xv)}
                                cy={y(yv)}
                                r={hover?.ship_id === s.ship_id ? R + 2 : R}
                                fill={col}
                                stroke={c.chartBg}
                                strokeWidth={2}
                                opacity={0.92}
                            />
                        );
                    })}
                    {labels.map(({ s, lx, ly }) => (
                        <text key={`l${s.ship_id}`} x={lx} y={ly} fontSize={11} fill={c.labelStrong}
                            pointerEvents="none"
                            stroke={c.chartBg} strokeWidth={3} paintOrder="stroke">{s.name}</text>
                    ))}
                    {/* Hit targets larger than the marks, drawn last. */}
                    {plotted.map(({ s, xv, yv }) => (
                        <circle key={`h${s.ship_id}`} cx={x(xv)} cy={y(yv)} r={11} fill="transparent"
                            onMouseEnter={() => setHover(s)} onMouseLeave={() => setHover((h) => (h?.ship_id === s.ship_id ? null : h))} />
                    ))}
                </svg>
                {hover && hoverPt && tip && (
                    <div
                        className="pointer-events-none absolute z-10 rounded border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] shadow"
                        style={{
                            left: `${(tip.px / W) * 100}%`,
                            top: `${(tip.py / H) * 100}%`,
                            transform: `translate(${tip.px > W * 0.65 ? 'calc(-100% - 12px)' : '12px'}, ${tip.py > H * 0.6 ? 'calc(-100% - 8px)' : '8px'})`,
                        }}
                    >
                        <div className="font-semibold">{hover.name} <span className="font-normal text-[var(--text-secondary)]">T{hover.tier} · {hover.nation}</span></div>
                        <div className="text-[var(--text-secondary)]">
                            {hullTitle(hover.hull)}
                            {hover.caliber !== null && hover.barrels !== null ? ` · ${hover.barrels} × ${hover.caliber} mm` : ''}
                            {hover.reload !== null ? ` · ${hover.reload}s` : ''}
                        </div>
                        <div>{modeLabel(hover.primary)}{hover.secondary ? `, then ${modeLabel(hover.secondary)}` : ''}{hover.tags.length ? ` · ${hover.tags.join(', ')}` : ''}</div>
                        {hover.clones.length > 0 && <div className="text-[var(--text-secondary)]">Same numbers: {hover.clones.join(', ')}</div>}
                        {hover.gp && (
                            <div className="text-[var(--text-secondary)]">
                                {[
                                    hover.gp.conceal !== null ? `Conceal ${hover.gp.conceal} km` : null,
                                    hover.range !== null ? `range ${hover.range} km` : null,
                                    hover.gp.sigma !== null ? `σ ${hover.gp.sigma}` : null,
                                ].filter(Boolean).join(' · ')}
                                {hover.gp.radar_km ? ` · radar ${hover.gp.radar_km} km` : ''}
                            </div>
                        )}
                        <div>{xM.label}: {fmt(hoverPt.xv, xM.unit)}</div>
                        <div>{yM.label}: {fmt(hoverPt.yv, yM.unit)}</div>
                    </div>
                )}
            </div>

            <details className="text-sm text-[var(--text-secondary)]">
                <summary className="cursor-pointer">Table of the {plotted.length} ships shown</summary>
                <table className="mt-2 w-full text-left text-xs">
                    <thead>
                        <tr className="border-b border-[var(--border)]">
                            <th className="py-1">Ship</th><th>Tier</th><th>Hull</th><th>Primary</th><th>Runner-up</th><th>Tags</th>
                            <th className="text-right">{xM.label}</th><th className="text-right">{yM.label}</th>
                        </tr>
                    </thead>
                    <tbody>
                        {table.map(({ s, xv, yv }) => (
                            <tr key={s.ship_id} className="border-b border-[var(--border)]/40">
                                <td className="py-0.5 text-[var(--text-primary)]">{s.name}</td>
                                <td>{s.tier}</td><td>{hullShort(s.hull)}</td><td>{modeLabel(s.primary)}</td>
                                <td>{s.secondary ? modeLabel(s.secondary) : ''}</td><td>{s.tags.join(', ')}</td>
                                <td className="text-right tabular-nums">{fmt(xv, xM.unit)}</td>
                                <td className="text-right tabular-nums">{fmt(yv, yM.unit)}</td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </details>
        </section>
    );
}
