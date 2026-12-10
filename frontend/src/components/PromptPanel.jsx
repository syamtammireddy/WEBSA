import { Play, RotateCcw, Save } from 'lucide-react';

const samplePrompts = [
  'Go to Amazon and search iPhone 16',
  'Go to Amazon and search running shoes',
  'Go to Amazon and search phone cases'
];

export default function PromptPanel({
  prompt,
  browser,
  maxRetries,
  sessionId,
  saveSessionName,
  sessions,
  loading,
  onChange,
  onRun
}) {
  return (
    <section className="ios-panel p-4 md:p-5">
      <div className="mb-4">
        <h2 className="text-lg font-semibold">Amazon Test Builder</h2>
        <p className="text-sm text-muted">Search Amazon India and capture screenshots of the run.</p>
      </div>

      <textarea
        aria-label="Amazon test prompt"
        className="control min-h-[150px] w-full resize-y p-4 text-sm leading-6"
        value={prompt}
        onChange={(event) => onChange('prompt', event.target.value)}
        placeholder="Search Amazon for a product..."
      />

      <div className="mt-3 flex flex-wrap gap-2">
        {samplePrompts.map((sample) => (
          <button
            key={sample}
            type="button"
            className="rounded-full border border-line bg-surface/60 px-3 py-1.5 text-xs text-muted transition hover:border-highlight hover:text-highlight"
            onClick={() => onChange('prompt', sample)}
          >
            {sample}
          </button>
        ))}
      </div>

      <div className="mt-5 grid gap-3 sm:grid-cols-3">
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-muted">Browser</span>
          <select className="control h-11 w-full px-3 text-sm" value={browser} onChange={(event) => onChange('browser', event.target.value)}>
            <option value="chromium">Chromium</option>
            <option value="firefox">Firefox</option>
            <option value="webkit">WebKit</option>
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-muted">Saved Session</span>
          <select className="control h-11 w-full px-3 text-sm" value={sessionId} onChange={(event) => onChange('sessionId', event.target.value)}>
            <option value="">No session</option>
            {sessions.map((session) => (
              <option key={session.id} value={session.id}>
                {session.name}
              </option>
            ))}
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block text-xs font-medium text-muted">Retries</span>
          <input
            className="control h-11 w-full px-3 text-sm"
            type="number"
            min="0"
            max="5"
            value={maxRetries}
            onChange={(event) => onChange('maxRetries', event.target.value)}
          />
        </label>
      </div>

      <div className="mt-3 grid gap-3 md:grid-cols-[1fr_auto_auto]">
        <input
          aria-label="Session name (optional)"
          aria-describedby="session-name-help"
          className="control h-11 px-3 text-sm"
          value={saveSessionName}
          onChange={(event) => onChange('saveSessionName', event.target.value)}
          placeholder="Session name (optional)"
        />
        <button
          type="button"
          className="inline-flex h-11 items-center justify-center gap-2 rounded-lg border border-line bg-surface/60 px-4 text-sm text-ink transition hover:border-outline"
          onClick={() => onChange('saveSessionName', '')}
        >
          <RotateCcw className="h-4 w-4" />
          Clear
        </button>
        <button
          type="button"
          className="inline-flex h-11 items-center justify-center gap-2 rounded-lg bg-accent px-5 text-sm font-semibold text-white transition hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
          disabled={loading || !prompt.trim()}
          onClick={onRun}
        >
          {saveSessionName ? <Save className="h-4 w-4" /> : <Play className="h-4 w-4" />}
          {loading ? 'Starting...' : 'Run Test'}
        </button>
      </div>
      <p id="session-name-help" className="mt-2 text-xs text-muted">
        Name a session to save its cookies and site storage at the end of the run.
      </p>
    </section>
  );
}
