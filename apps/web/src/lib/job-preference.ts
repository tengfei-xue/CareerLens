// 求职方向与意向城市都是多选值，接口与个人背景里统一以“、”拼接存储。
// 这里把拆分与回写收敛成一组纯函数，多选语义（可同时保留多个城市）才有可验证的落点。
const SEPARATORS = /[、，,/／;；|｜]/;

export function splitPreference(value: string): string[] {
  return value.split(SEPARATORS).map((part) => part.trim()).filter(Boolean);
}

export function joinPreference(values: string[]): string {
  return [...new Set(values.map((value) => value.trim()).filter(Boolean))].join("、");
}

export function togglePreference(list: string[], value: string, checked: boolean): string[] {
  return checked ? [...new Set([...list, value])] : list.filter((item) => item !== value);
}
