import { useState } from 'react';
import { Wrench, X } from 'lucide-react';
import { Button } from './ui/button';
import './tool-limits.css';

/** What each reduced tool set leaves out. Matches TOOL_SET_LIMITS in tuning.py. */
const missing: Record<string, string> = {
  coding: 'Extension, MCP and team tools',
  minimal: 'Search, extension, MCP and team tools',
};

/** Says when the model's settings switch tools off, so configured ones never just vanish. */
export function ToolLimits({
  model,
  toolSet,
  disabled,
  onRestore,
}: {
  model: string;
  toolSet?: string;
  disabled: boolean;
  onRestore: () => Promise<void>;
}) {
  // Dismissed for this model until the app reopens, not separately in every chat.
  const [dismissed, setDismissed] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const tools = missing[toolSet || ''];
  const key = `${model} ${toolSet}`;
  if (!tools || dismissed.includes(key)) return null;
  const restore = async () => {
    setSaving(true);
    try {
      await onRestore();
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="tool-limits" role="note" aria-label="Tools turned off">
      <Wrench size={13} aria-hidden="true" />
      <span>
        {tools} are off in the settings for <b>{model.replace(/^ollama\//, '')}</b>.
      </span>
      <Button variant="ghost" size="sm" disabled={disabled || saving} onClick={restore}>
        {saving ? 'Saving…' : 'Use all tools'}
      </Button>
      <button
        type="button"
        aria-label="Dismiss tools notice"
        onClick={() => setDismissed([...dismissed, key])}
      >
        <X size={13} />
      </button>
    </div>
  );
}
