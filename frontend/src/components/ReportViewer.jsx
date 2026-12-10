import { ExternalLink, FileText } from 'lucide-react';
import { assetUrl } from '../services/api.js';

export default function ReportViewer({ run }) {
  const report = run?.report_url ? assetUrl(run.report_url) : '';

  return (
    <section className="ios-panel p-4">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-highlight" />
          <h2 className="text-sm font-semibold">Evidence Report</h2>
        </div>
        {report && (
          <a className="inline-flex items-center gap-1 text-xs text-highlight hover:text-ink" href={report} target="_blank" rel="noreferrer">
            <ExternalLink className="h-3.5 w-3.5" />
            Open
          </a>
        )}
      </div>
      {report ? (
        <iframe title="HTML report" src={report} className="h-[420px] w-full rounded-lg border border-line bg-surface" />
      ) : (
        <div className="grid h-[420px] place-items-center rounded-lg border border-dashed border-line bg-surface/60 text-sm text-muted">
          The HTML report loads when execution finishes.
        </div>
      )}
    </section>
  );
}
