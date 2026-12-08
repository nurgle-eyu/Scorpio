import DOMPurify from 'dompurify';
import { useMemo, type MouseEvent } from 'react';
import type { InteractionMode } from '../types';

interface RichMessageRendererProps {
  rawContent: string;
  displayContent?: string;
  mode: InteractionMode;
  disabled?: boolean;
  onQuickAction?: (prompt: string) => void;
}

const ALLOWED_TAGS = [
  'div',
  'section',
  'article',
  'header',
  'footer',
  'aside',
  'details',
  'summary',
  'table',
  'thead',
  'tbody',
  'tfoot',
  'tr',
  'th',
  'td',
  'span',
  'p',
  'strong',
  'b',
  'em',
  'i',
  'u',
  's',
  'del',
  'mark',
  'small',
  'sub',
  'sup',
  'br',
  'hr',
  'ul',
  'ol',
  'li',
  'dl',
  'dt',
  'dd',
  'code',
  'pre',
  'blockquote',
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'button',
  'progress',
  'meter',
];

const ALLOWED_ATTR = [
  'class',
  'style',
  'title',
  'role',
  'open',
  'colspan',
  'rowspan',
  'value',
  'max',
  'min',
  'type',
  'data-quick-action',
  'data-prompt',
  'data-label',
  'data-action',
  'data-status',
  'data-key',
  'data-value',
  'aria-label',
  'aria-expanded',
  'aria-hidden',
];

const FORBID_TAGS = [
  'script',
  'style',
  'iframe',
  'object',
  'embed',
  'applet',
  'svg',
  'math',
  'form',
  'input',
  'textarea',
  'select',
  'option',
  'link',
  'meta',
  'base',
  'img',
  'video',
  'audio',
  'source',
  'picture',
];

const FORBID_ATTR = [
  'onerror',
  'onload',
  'onclick',
  'onmouseover',
  'onmouseenter',
  'onfocus',
  'onblur',
  'onanimationstart',
  'ontoggle',
  'href',
  'src',
  'srcdoc',
  'action',
  'formaction',
  'xlink:href',
  'poster',
  'background',
];

const UNSAFE_CSS_RE =
  /(?:url\s*\(|@import|expression\s*\(|javascript\s*:|vbscript\s*:|data\s*:|behavior\s*:|-moz-binding|\\|<\/)/i;
const UNSAFE_ATTR_VAL_RE = /(?:javascript\s*:|vbscript\s*:|data\s*:\s*text\/html)/i;
const HTML_TAG_RE = /<[a-zA-Z!/][^>]*>/;

let hooksInstalled = false;

function ensureDomPurifyHooks(): void {
  if (hooksInstalled) return;
  hooksInstalled = true;
  DOMPurify.addHook('uponSanitizeAttribute', (_node, data) => {
    const attrName = data.attrName.toLowerCase();
    const attrVal = data.attrValue || '';
    if (attrName.startsWith('on') || UNSAFE_ATTR_VAL_RE.test(attrVal)) {
      data.keepAttr = false;
      return;
    }
    if (attrName === 'style') {
      if (UNSAFE_CSS_RE.test(attrVal)) {
        // Strip unsafe CSS declarations individually
        const safeDecls = attrVal
          .split(';')
          .map((d) => d.trim())
          .filter((d) => d.includes(':') && !UNSAFE_CSS_RE.test(d));
        if (safeDecls.length === 0) {
          data.keepAttr = false;
        } else {
          data.attrValue = safeDecls.join('; ');
        }
      }
    }
    if (attrName === 'type' && _node.nodeName.toLowerCase() === 'button') {
      data.attrValue = 'button';
    }
  });
}

function escapeHtmlText(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;');
}

function renderLightweightMarkdownSegment(segment: string): string {
  let html = escapeHtmlText(segment);
  // Inline code
  html = html.replace(/`([^`\n]+)`/g, '<code class="px-1 py-0.5 rounded bg-[var(--bg-surface-soft)] font-mono text-[12.5px]">$1</code>');
  // Bold & italic
  html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  html = html.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  // Blockquotes & line breaks
  html = html.replace(/^&gt;\s?(.*)$/gm, '<blockquote class="border-l-2 border-[var(--border-warm)] pl-3 my-1 text-[var(--text-secondary)]">$1</blockquote>');
  html = html.replace(/\n/g, '<br />');
  return html;
}

/**
 * Strictly sanitize pure HTML/CSS + lightweight Markdown using DOMPurify whitelist.
 * Blocks <script>, on* handlers, javascript:, <iframe>, external images/CSS url().
 */
export function sanitizeTheaterHtml(input: string): string {
  ensureDomPurifyHooks();
  const hasHtml = HTML_TAG_RE.test(input);
  let assembled: string;

  if (!hasHtml) {
    assembled = renderLightweightMarkdownSegment(input);
  } else {
    // Convert plain text paragraphs around HTML status cards while keeping HTML tags intact
    const lines = input.split('\n');
    const out: string[] = [];
    for (const line of lines) {
      if (HTML_TAG_RE.test(line)) {
        out.push(line);
      } else if (line.trim() === '') {
        out.push('<br />');
      } else {
        out.push(`<p class="my-1">${renderLightweightMarkdownSegment(line)}</p>`);
      }
    }
    assembled = out.join('\n');
  }

  return DOMPurify.sanitize(assembled, {
    ALLOWED_TAGS,
    ALLOWED_ATTR,
    FORBID_TAGS,
    FORBID_ATTR,
    ALLOW_DATA_ATTR: false,
    ALLOW_UNKNOWN_PROTOCOLS: false,
    SAFE_FOR_TEMPLATES: true,
    RETURN_TRUSTED_TYPE: false,
  });
}

export function RichMessageRenderer({
  rawContent,
  displayContent,
  mode,
  disabled = false,
  onQuickAction,
}: RichMessageRendererProps) {
  const effectiveText = displayContent !== undefined ? displayContent : rawContent;

  const sanitizedHtml = useMemo(() => {
    if (mode === 'chat') return null;
    return sanitizeTheaterHtml(effectiveText);
  }, [effectiveText, mode]);

  // Companion chat mode strictly stays minimal plain text bubble
  if (mode === 'chat' || sanitizedHtml === null) {
    return <span className="whitespace-pre-wrap">{rawContent}</span>;
  }

  const handleClick = (ev: MouseEvent<HTMLDivElement>) => {
    if (disabled || !onQuickAction) return;
    const target = ev.target as HTMLElement | null;
    const btn = target?.closest<HTMLElement>('[data-quick-action], [data-prompt]');
    if (!btn) return;
    const prompt = btn.getAttribute('data-quick-action') || btn.getAttribute('data-prompt') || '';
    if (prompt.trim()) {
      ev.preventDefault();
      onQuickAction(prompt.trim());
    }
  };

  return (
    <div
      onClick={handleClick}
      className="cc-rich-message space-y-1.5 leading-relaxed [&_button.cc-quick-btn]:inline-flex [&_button.cc-quick-btn]:items-center [&_button.cc-quick-btn]:transition-colors [&_button.cc-quick-btn]:hover:border-[var(--accent)] [&_button.cc-quick-btn]:hover:text-[var(--accent)] [&_table]:w-full [&_table]:border-collapse [&_th]:text-left [&_th]:px-2 [&_th]:py-1 [&_td]:px-2 [&_td]:py-1"
      dangerouslySetInnerHTML={{ __html: sanitizedHtml }}
    />
  );
}
