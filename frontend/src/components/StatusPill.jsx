const styles = {
  queued: 'bg-track text-ink',
  planning: 'bg-highlight/20 text-highlight border-highlight/30',
  executing: 'bg-accent/20 text-accent border-accent/30',
  passed: 'bg-emerald-500/20 text-emerald-800 border-emerald-400/30',
  failed: 'bg-rose-500/20 text-rose-800 border-rose-400/30',
  cancelled: 'bg-amber-500/20 text-amber-800 border-amber-400/30'
};

export default function StatusPill({ status = 'queued' }) {
  return (
    <span className={`inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-semibold ${styles[status] || styles.queued}`}>
      {status}
    </span>
  );
}

