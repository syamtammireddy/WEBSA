import { Clock, RefreshCw } from 'lucide-react';
import { formatDate } from '../utils/date.js';
import StatusPill from './StatusPill.jsx';

export default function HistoryPanel({ history, activeRunId, onSelect, onRefresh }) {
  return (
    <section className="ios-panel p-4">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Clock className="h-4 w-4 text-highlight" />
          <h2 className="text-sm font-semibold">History</h2>
        </div>
        <button
          type="button"
          className="grid h-8 w-8 place-items-center rounded-lg border border-line bg-surface/60 text-muted hover:border-highlight hover:text-highlight"
          onClick={onRefresh}
          title="Refresh history"
        >
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>
      <div className="space-y-2">
        {history.length === 0 ? (
          <p className="rounded-lg border border-dashed border-line p-4 text-sm text-muted">No runs yet.</p>
        ) : (
          history.map((run) => (
            <button
              key={run.id}
              type="button"
              className={`w-full rounded-lg border p-3 text-left transition ${
                activeRunId === run.id ? 'border-highlight bg-highlight/10' : 'border-line bg-surface/50 hover:border-outline'
              }`}
              onClick={() => onSelect(run.id)}
            >
              <div className="mb-2 flex items-center justify-between gap-2">
                <StatusPill status={run.status} />
                <span className="text-xs text-muted">{formatDate(run.created_at)}</span>
              </div>
              <p className="line-clamp-2 text-sm text-ink">{run.prompt}</p>
            </button>
          ))
        )}
      </div>
    </section>
  );
}

