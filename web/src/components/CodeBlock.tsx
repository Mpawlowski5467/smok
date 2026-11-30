import { memo, useEffect, useMemo, useState, type ReactNode } from 'react';
import type { ElementContent, RootContent } from 'hast';
import { Check, Copy } from 'lucide-react';
import { copyText } from '@/lib/clipboard';
import { loadedHighlighter, loadHighlighter } from '@/lib/highlight';
import './code-block.css';

export function CopyButton({
  text,
  label,
  className = '',
}: {
  text: string;
  label: string;
  className?: string;
}) {
  const [outcome, setOutcome] = useState<'' | 'Copied' | 'Copy failed'>('');
  useEffect(() => {
    if (!outcome) return;
    const timer = setTimeout(() => setOutcome(''), 1600);
    return () => clearTimeout(timer);
  }, [outcome]);
  return (
    <button
      type="button"
      className={'copy-button ' + className}
      aria-label={label}
      title={label}
      onClick={async () => setOutcome((await copyText(text)) ? 'Copied' : 'Copy failed')}
    >
      {outcome === 'Copied' ? (
        <Check size={12} aria-hidden="true" />
      ) : (
        <Copy size={12} aria-hidden="true" />
      )}
      <span role="status">{outcome}</span>
    </button>
  );
}

// Token trees become elements, never markup strings, so model output cannot inject HTML.
function tokens(nodes: (RootContent | ElementContent)[]): ReactNode[] {
  return nodes.map((node, index) =>
    node.type === 'text' ? (
      node.value
    ) : node.type === 'element' ? (
      <span
        key={index}
        className={
          Array.isArray(node.properties.className) ? node.properties.className.join(' ') : undefined
        }
      >
        {tokens(node.children)}
      </span>
    ) : null,
  );
}

// Past this size a block is shown plain so one large paste cannot stall the transcript.
const highlightLimit = 40_000;

export const CodeBlock = memo(function CodeBlock({
  code,
  language,
}: {
  code: string;
  language: string;
}) {
  const [highlighter, setHighlighter] = useState(loadedHighlighter);
  useEffect(() => {
    if (highlighter || !language) return;
    let alive = true;
    loadHighlighter().then(
      (value) => {
        if (alive) setHighlighter(() => value);
      },
      () => {},
    );
    return () => {
      alive = false;
    };
  }, [highlighter, language]);
  const tree = useMemo(() => {
    if (!highlighter || !language || code.length > highlightLimit) return;
    try {
      return highlighter(language, code);
    } catch {
      return;
    }
  }, [highlighter, language, code]);
  return (
    <div className="code-block" data-highlighted={tree ? 'true' : undefined}>
      <div className="code-block-bar">
        <span>{language || 'text'}</span>
        <CopyButton text={code} label="Copy code" />
      </div>
      <pre>
        <code className={language ? 'language-' + language : undefined}>
          {tree ? tokens(tree.children) : code}
        </code>
      </pre>
    </div>
  );
});
