import { Activity, Circle, Terminal } from 'lucide-react';
import { formatTime } from '../utils/date.js';

const eventColor = {
  status: 'text-highlight',
  log: 'text-muted',
  step_started: 'text-accent',
  step_finished: 'text-emerald-800',
  report: 'text-violet-800'
};

export default function ExecutionConsole({ events, connected }) {
  // Step starts also arrive as generic logs carrying the same step payload.
  const consoleEvents = events.filter((event) => event.type !== 'log' || !event.payload?.step);

  return (
    <section className="ios-panel flex min-h-[360px] flex-col p-4">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Terminal className="h-4 w-4 text-highlight" />
          <h2 className="text-sm font-semibold">Live Execution</h2>
        </div>
        <span className={`inline-flex items-center gap-2 text-xs ${connected ? 'text-emerald-800' : 'text-muted'}`}>
          <Circle className={`h-2.5 w-2.5 ${connected ? 'fill-emerald-600' : 'fill-muted'}`} />
          {connected ? 'Connected' : 'Idle'}
        </span>
      </div>
      <div className="min-h-0 flex-1 overflow-auto rounded-lg border border-line bg-surface/80 p-3 font-mono text-xs">
        {consoleEvents.length === 0 ? (
          <div className="flex h-full min-h-[260px] items-center justify-center text-muted">
            <div className="text-center">
              <Activity className="mx-auto mb-3 h-7 w-7" />
              Execution logs will appear here.
            </div>
          </div>
        ) : (
          <div className="space-y-2">
            {consoleEvents.map((event, index) => (
              <div key={`${event.timestamp}-${index}`} className="grid grid-cols-[76px_1fr] gap-3">
                <span className="text-muted">{formatTime(event.timestamp)}</span>
                <span className={eventColor[event.type] || 'text-muted'}>{event.message}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

