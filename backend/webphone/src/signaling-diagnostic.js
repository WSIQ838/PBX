// SIP.js may include raw SIP messages, addresses and credentials in log text.
// Emit only a fixed category for selected protocol/transport problems.
export function signalingDiagnostic(level,category,content){
  if(!["warn","error"].includes(level)||typeof content!=="string")return "";
  if(category==="sip.Parser"){
    if(content.startsWith("error parsing first line of SIP message:"))return "parse-start-line";
    const header=content.match(/^error parsing header '([A-Za-z-]+)'$/)?.[1]?.toLowerCase();
    if(["via","from","to","contact","record-route","call-id","cseq","max-forwards",
        "content-length","content-type","www-authenticate","proxy-authenticate","refer-to"].includes(header))
      return "parse-header-"+header;
    if(content==="no CRLF found, not a SIP message, discarded"||content==="malformed message")return "parse-framing";
    return "parse-rejected";
  }
  if(category==="sip.UserAgent"){
    if(content==="Failed to parse incoming message. Dropping.")return "parse-rejected";
    if(/request while stopped\. Dropping\.$/.test(content))return "agent-stopped";
    if(content.includes("missing mandatory header field"))return "missing-header";
    if(content.includes("Via sent-by"))return "via-mismatch";
    if(content.includes("Content-Length"))return "content-length";
  }
  if(category==="sip.user-agent-core"&&content==="Request-URI does not point to us.")return "uri-mismatch";
  if(category==="sip.Transport"&&level==="error")return "transport-error";
  return "";
}
