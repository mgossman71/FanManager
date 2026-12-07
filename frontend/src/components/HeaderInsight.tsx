import { useState } from 'react';
import type { HeaderInsight as Insight } from '../types';

const ROLE_STYLE: Record<string, string> = {
  cpu: 'bg-accent/20 text-accent',
  pump: 'bg-purple-500/20 text-purple-300',
  chassis: 'bg-surface-3 text-gray-200',
  chipset: 'bg-surface-3 text-gray-200',
  other: 'bg-surface-3 text-gray-200',
  unknown: 'bg-surface-2 text-gray-400',
};

const CONFIDENCE: Record<string, { label: string; cls: string; help: string }> = {
  confirmed: { label: 'confirmed', cls: 'text-success', help: 'You confirmed this with Identify.' },
  high: { label: 'high confidence', cls: 'text-success', help: 'Board profile and BIOS settings agree.' },
  medium: { label: 'likely', cls: 'text-gray-300', help: 'From the board profile; not physically confirmed.' },
  low: { label: 'guess', cls: 'text-warning', help: 'Weak or conflicting evidence. Use Identify to be sure.' },
  none: { label: 'unknown', cls: 'text-gray-500', help: 'No evidence about what is on this header.' },
};

const KIND_ICON: Record<string, string> = { board: '📋', bios: '⚙️', tach: '📈', user: '✅', note: 'ℹ️' };
const KIND_LABEL: Record<string, string> = { board: 'Board', bios: 'BIOS', tach: 'Tach', user: 'You', note: 'Note' };

/** Role badge row for a fan card: what this header probably is, and why. */
export function InsightBadges({ insight }: { insight: Insight }) {
  const conf = CONFIDENCE[insight.confidence] ?? CONFIDENCE.none;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      <span className={`px-2 py-0.5 rounded ${ROLE_STYLE[insight.likely_role]}`}>
        {insight.likely_role === 'unknown' ? 'Unknown header' : insight.role_name}
        {insight.board_header && <span className="opacity-70"> · {insight.board_header}</span>}
      </span>
      <span className={conf.cls} title={conf.help}>{conf.label}</span>
      {insight.presence === 'probably_empty' && (
        <span className="px-2 py-0.5 rounded bg-warning/20 text-warning"
          title="The header is being driven but its tach reads 0 RPM.">No fan detected?</span>
      )}
      {insight.presence === 'no_tach' && (
        <span className="px-2 py-0.5 rounded bg-surface-2 text-gray-400"
          title="You recorded this header as having no speed signal (e.g. a hub).">No speed signal</span>
      )}
      {insight.presence === 'marked_empty' && (
        <span className="px-2 py-0.5 rounded bg-surface-2 text-gray-500">Marked empty</span>
      )}
    </div>
  );
}

/** Expandable evidence list. */
export function InsightDetails({ insight }: { insight: Insight }) {
  const [open, setOpen] = useState(false);
  const fw = insight.firmware;
  return (
    <div className="text-xs">
      <button onClick={() => setOpen(!open)} className="text-gray-400 hover:text-gray-200">
        {open ? '▾' : '▸'} Why we think this
      </button>
      {open && (
        <div className="mt-2 space-y-2 bg-surface-2/50 rounded p-2">
          <ul className="space-y-1.5">
            {insight.evidence.map((e, i) => (
              <li key={i} className="flex gap-2">
                <span title={KIND_LABEL[e.kind]}>{KIND_ICON[e.kind] ?? '•'}</span>
                <span className="text-gray-300">{e.text}</span>
              </li>
            ))}
          </ul>
          {(fw.temp_source || fw.drive) && (
            <dl className="grid grid-cols-[auto,1fr] gap-x-3 gap-y-0.5 text-gray-400 border-t border-surface-3 pt-2">
              {fw.temp_source && <><dt>BIOS temp source</dt><dd className="text-gray-300">{fw.temp_source}
                {fw.temp_source_c != null && ` (${fw.temp_source_c.toFixed(0)}°C now)`}</dd></>}
              {fw.drive && <><dt>Drive mode</dt><dd className="text-gray-300">{fw.drive === 'pwm' ? '4-pin PWM' : '3-pin DC (voltage)'}</dd></>}
              <dt>Tach input</dt><dd className="text-gray-300">{insight.tach.attr}: {insight.tach.rpm ?? '--'} RPM</dd>
            </dl>
          )}
          {insight.confidence !== 'confirmed' && (
            <p className="text-gray-500">Only <b>Identify…</b> proves which physical fan this is.</p>
          )}
        </div>
      )}
    </div>
  );
}
