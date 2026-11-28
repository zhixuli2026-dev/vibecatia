export type Effectivity = { configuration: string; starts_on: string; ends_on: string; first_serial: number; last_serial: number };
export type RangeDraft = Omit<Effectivity, "first_serial" | "last_serial"> & { first_serial: string; last_serial: string };
export const emptyRange: RangeDraft = { configuration: "", starts_on: "", ends_on: "", first_serial: "", last_serial: "" };
export const configurationCode = "[A-Za-z][A-Za-z0-9_\\-]{0,63}";
export const maxSerial = 999_999_999;

export function releaseRange(range: RangeDraft | null): Effectivity | null | undefined {
  if (!range) return null;
  const input = { ...range, first_serial: Number(range.first_serial), last_serial: Number(range.last_serial) };
  if (new RegExp(`^${configurationCode}$`).test(input.configuration) && input.starts_on && input.ends_on &&
      input.starts_on <= input.ends_on && Number.isInteger(input.first_serial) && Number.isInteger(input.last_serial) &&
      input.first_serial >= 1 && input.last_serial <= maxSerial && input.first_serial <= input.last_serial) return input;
  return undefined;
}

export function ReleaseRange({ value, change }: { value: RangeDraft; change: (next: RangeDraft) => void }) {
  return <fieldset><legend>生效范围</legend>
    <label>配置编码<input aria-label="配置编码" pattern={configurationCode} placeholder="Standard" value={value.configuration}
      onChange={event => change({ ...value, configuration: event.target.value })} /></label>
    {([["starts_on", "生效起日"], ["ends_on", "生效止日"]] as const).map(([key, label]) =>
      <label key={key}>{label}<input type="date" aria-label={label} value={value[key]}
        onChange={event => change({ ...value, [key]: event.target.value })} /></label>)}
    {([["first_serial", "起始序列号"], ["last_serial", "终止序列号"]] as const).map(([key, label]) =>
      <label key={key}>{label}<input type="number" aria-label={label} min={1} max={maxSerial} step={1} value={value[key]}
        onChange={event => change({ ...value, [key]: event.target.value })} /></label>)}
  </fieldset>;
}
