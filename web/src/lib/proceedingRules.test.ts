import { describe, expect, it } from 'vitest';
import {
  FORMAT_JURISDICTIONS,
  PROCEEDING_TYPES,
  getFormatJurisdictionMeta,
  getProceedingTypeMeta,
} from './proceedingRules';

describe('proceedingRules metadata helpers', () => {
  it('exposes the 4 required Jurisdictions with Texas UFM 55 as default and California 28-line rules', () => {
    expect(FORMAT_JURISDICTIONS.map((j) => j.id)).toEqual([
      'texas_ufm',
      'federal_jcus',
      'california_crc',
      'general_other',
    ]);
    expect(getFormatJurisdictionMeta('texas_ufm').qaPeriods).toBe(false);
    expect(getFormatJurisdictionMeta('california_crc').linesPerPage).toBe(28);
    expect(getFormatJurisdictionMeta('federal_jcus').qaPeriods).toBe(true);
    expect(getFormatJurisdictionMeta(undefined).id).toBe('texas_ufm');
  });

  it('exposes the 5 required Proceeding Types with appropriate Q/A and appearances flags', () => {
    expect(PROCEEDING_TYPES.map((p) => p.id)).toEqual([
      'court_hearing',
      'oral_deposition',
      'euo',
      'arbitration_admin',
      'recorded_media',
    ]);
    expect(getProceedingTypeMeta('recorded_media').allowQa).toBe(false);
    expect(getProceedingTypeMeta('recorded_media').hasAppearances).toBe(false);
    expect(getProceedingTypeMeta('euo').hasCourt).toBe(false);
    expect(getProceedingTypeMeta(undefined).id).toBe('court_hearing');
  });
});
