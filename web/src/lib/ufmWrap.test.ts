import { describe, expect, it } from 'vitest';
import {
  RULER_ONES,
  RULER_TENS,
  UFM_WIDTH,
  linePrefix,
  parseRawTurn,
  sent,
  wrapRecordText,
  wrapUfm,
  mmss,
  hms,
} from './ufmWrap';

describe('UFM wrapping parity with build_volume.py', () => {
  it('ruler strings are exactly 55 characters wide', () => {
    expect(RULER_TENS).toHaveLength(UFM_WIDTH);
    expect(RULER_ONES).toHaveLength(UFM_WIDTH);
  });

  it('adds two spaces after sentence endings but preserves Mr. and No. 1', () => {
    expect(sent('Okay. Call Mr. Stone on No. 1. Yes.')).toBe(
      'Okay.  Call Mr. Stone on No. 1.  Yes.'
    );
    expect(sent('Nos. 1 and 2 are admitted. Wait: Really?')).toBe(
      'Nos. 1 and 2 are admitted.  Wait:  Really?'
    );
  });

  it('wraps Q. and A. at 55 columns keeping every line <= 55 chars', () => {
    const wrapped = wrapRecordText(
      'Q',
      'Could you please state your full name for the record and spell your last name?'
    );
    expect(wrapped[0].startsWith('    Q.   Could')).toBe(true);
    for (const ln of wrapped) {
      expect(ln.length).toBeLessThanOrEqual(55);
    }
    expect(wrapped.length).toBe(2);
  });

  it('indents speaker turns by 14 spaces and separates label by 2 spaces', () => {
    const prefix = linePrefix('C', { C: 'THE COURT:' });
    expect(prefix).toBe('              THE COURT:  ');
    const wrapped = wrapRecordText(
      'C',
      'Cause No. 24-0192. Is both sides ready to proceed this morning?',
      { C: 'THE COURT:' }
    );
    expect(wrapped[0]).toBe('              THE COURT:  Cause No. 24-0192.  Is both');
    expect(wrapped[1]).toBe('sides ready to proceed this morning?');
  });

  it('parses raw lines with code and empty text safely', () => {
    expect(parseRawTurn('C: Call the docket.')).toEqual({
      code: 'C',
      text: 'Call the docket.',
    });
    expect(parseRawTurn('+: Continuation line')).toEqual({
      code: '+',
      text: 'Continuation line',
    });
  });

  it('wraps handles custom wrapUfm emptiness cleanly', () => {
    expect(wrapUfm('    Q.   ', '')).toEqual(['    Q.']);
  });

  it('formats timecodes consistently', () => {
    expect(mmss(12.4)).toBe('0:12');
    expect(mmss(111.1)).toBe('1:51');
    expect(hms(75.4)).toBe('00:01:15.4');
  });
});
