// Browser phone controller. No credentials are written to storage or logged.
export function dialTarget(value, domain) {
  const n = value.trim();
  if (!/^(?:[1-9][0-9]{2,3}|\*(?:43|97|8|4[5-9][1-9][0-9]{2,3}|5[123][1-9][0-9]{2,3}\*[1-9][0-9]{2,3}))$/.test(n) ||
      /^(?:911|933|112|999|988)$/.test(n)) throw Error("Enter an internal extension or supported feature code.");
  return "sip:" + n + "@" + domain;
}
// Number preparation never sends DTMF or originates a call. The existing
// dialTarget validator remains authoritative when the explicit Call action runs.
export function editDialNumber(value, key) {
  if(key==="clear")return "";
  if(key==="backspace")return value.slice(0,-1);
  if(typeof key==="string"&&/^[0-9*#]$/.test(key)&&/^[0-9*#]{0,11}$/.test(value))return value+key;
  return value;
}
// Directory navigation prepares an internal extension, never a feature code,
// emergency number, external phone or automatic call.
export function directoryDialNumber(value,profile) {
  if(typeof value!=="string" || !/^[1-9][0-9]{2,3}$/.test(value) || value===profile.extension)return "";
  try{dialTarget(value,profile.sip_domain);return value;}catch{return "";}
}
