import React from 'react';

export type StatusTone =
  | 'accent'
  | 'ink'
  | 'muted'
  | 'success'
  | 'yellow'
  | 'warning'
  | 'danger'
  | 'info'
  | 'neutral';

interface StatusLabelProps {
  tone?: StatusTone;
  label: string;
  title?: string;
  variant?: 'dot' | 'badge';
}

export const StatusLabel: React.FC<StatusLabelProps> = ({
  tone = 'muted',
  label,
  title,
  variant = 'badge',
}) => {
  return (
    <span
      className={`ps-status ps-status-${tone}${variant === 'badge' ? ' is-badge' : ''}`}
      title={title}
    >
      <span className="ps-status-dot" aria-hidden="true" />
      <span className="ps-status-text">{label}</span>
    </span>
  );
};
