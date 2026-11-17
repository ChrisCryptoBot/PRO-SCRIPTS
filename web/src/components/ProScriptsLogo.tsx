import React from 'react';

interface ProScriptsLogoProps {
  showWordmark?: boolean;
  size?: number;
}

export const BRAND_NAME = 'VeriKat Pro';

/**
 * VeriKat Pro brand lockup: vector reproduction of the red "KV" monogram,
 * optionally followed horizontally by the "VeriKat Pro" wordmark in Courier New.
 * `size` is the monogram height in px.
 */
export const ProScriptsLogo: React.FC<ProScriptsLogoProps> = ({
  showWordmark = false,
  size = 24,
}) => {
  const width = Math.round(size * 1.56);
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 10,
        minWidth: 0,
        lineHeight: 1,
      }}
    >
      <svg
        width={width}
        height={size}
        viewBox="0 0 156 100"
        fill="#ab1227"
        xmlns="http://www.w3.org/2000/svg"
        role="img"
        aria-label={showWordmark ? undefined : BRAND_NAME}
        aria-hidden={showWordmark ? true : undefined}
        style={{ flexShrink: 0, display: 'block' }}
      >
        {/* K stem with flared foot */}
        <path d="M0,2 Q0,0 2,0 L19,0 L19,83 C19,94 12,100 2,100 Q0,100 0,98 Z" />
        {/* K arm, crossbar and leg */}
        <path d="M19,44 L35.5,44 L62.5,1.5 Q63.5,0 65.5,0 L80,0 Q83,0 81.4,2.6 L55.6,45 C52.5,49 56,52.5 62.8,57.5 L84.6,100 L66,100 L46.5,65 Q44,59.5 38.5,59.5 L19,59.5 Z" />
        {/* V with chevron left arm */}
        <path d="M80.7,21.5 L70.2,40 Q69.4,41.5 70.2,43 L95.5,96.5 Q97.5,100 101.5,100 L107,100 Q111,100 113,96.5 L155.2,2.5 Q156,0 153.5,0 L141,0 Q138.5,0 137.6,2 L104.6,76.2 L82.2,22 Q81.5,20.5 80.7,21.5 Z" />
      </svg>
      {showWordmark && (
        <span
          style={{
            fontFamily: "'Courier New', Courier, monospace",
            fontWeight: 700,
            fontSize: 16,
            letterSpacing: '-0.03em',
            color: '#201E1D',
            whiteSpace: 'nowrap',
            lineHeight: 1,
          }}
        >
          {BRAND_NAME}
        </span>
      )}
    </span>
  );
};
