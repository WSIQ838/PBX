"use strict";
const assert=require("node:assert/strict");
const {parse,compare,parseBookings}=require("../backend/static/calendar-busy.js");
const snapshot=(...lines)=>["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//Synthetic lab//EN","BEGIN:VFREEBUSY","UID:private-id","ATTENDEE:mailto:private@example.invalid",...lines,"END:VFREEBUSY","END:VCALENDAR",""].join("\r\n");
const p=parse(snapshot(
  "FREEBUSY:20270101T090000Z/20270101T100000Z,",
  " 20270101T110000Z/PT30M",
  "FREEBUSY;FBTYPE=BUSY-TENTATIVE:20270101T093000Z/20270101T103000Z",
  "FREEBUSY;FBTYPE=FREE:20270101T080000Z/20270101T120000Z"
));
assert.equal(p.total,4);
assert.equal(p.periods.length,3);
assert(!JSON.stringify(p).includes("private"));
const t=value=>Date.parse("2027-01-01T"+value+":00Z")/1000;
const rows=[
  {number:"201",name:"Meeting one",start:t("08:00"),end:t("09:00")},
  {number:"202",name:"Meeting two",start:t("09:00"),end:t("09:30")},
  {number:"203",name:"Meeting three",start:t("09:30"),end:t("10:30")},
  {number:"204",name:"Meeting four",start:t("10:30"),end:t("11:00")},
  {number:"205",name:"Meeting five",start:t("11:00"),end:t("11:30")}
];
assert.deepEqual(compare(rows,p).map(x=>[x.number,x.busy,x.tentative]),[["202",1,0],["203",1,1],["205",1,0]]);
for(const invalid of [
  "", snapshot("BEGIN:VEVENT","END:VEVENT"),
  snapshot("FREEBUSY;TZID=America/Los_Angeles:20270101T090000/20270101T100000"),
  snapshot("FREEBUSY:20270230T090000Z/20270301T100000Z"),
  snapshot("FREEBUSY:20270101T250000Z/20270102T100000Z"),
  snapshot("FREEBUSY:20270101T090000Z/P0D"),
  snapshot("FREEBUSY:20270101T090000Z/P2DT"),
  snapshot("FREEBUSY:20270101T090000Z/P32D"),
  snapshot("FREEBUSY:20270101T090000Z/20270101T090000Z"),
  snapshot("FREEBUSY;FBTYPE=OTHER:20270101T090000Z/PT1H"),
  snapshot("FREEBUSY:"+Array(501).fill("20270101T090000Z/PT1H").join(",")),
  snapshot("COMMENT:"+"x".repeat(65536)),
  snapshot("COMMENT:\u0000")
])assert.throws(()=>parse(invalid));
assert.deepEqual(compare(rows,parse(snapshot("FREEBUSY;FBTYPE=FREE:20270101T080000Z/PT4H"))),[]);
assert.throws(()=>compare([{start:0,end:0}],p));
console.log("Local VFREEBUSY comparison passed UTC, duration, folded lines, privacy, boundary and malformed-input checks.");

const bookingFile=(...events)=>["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//Synthetic local export//EN",...events.flatMap(event=>["BEGIN:VEVENT",...event,"END:VEVENT"]),"END:VCALENDAR",""].join("\r\n");
const simple=["UID:private-uid","SUMMARY:Private title","ATTENDEE:mailto:private@example.invalid","DTSTART:20270101T090000Z","DTEND:20270101T100000Z"];
assert.deepEqual(parseBookings(bookingFile(simple)),[{start:t("09:00"),end:t("10:00")}]);
assert(!JSON.stringify(parseBookings(bookingFile(simple))).includes("private"));
assert.equal(parseBookings(bookingFile(simple,simple)).length,2);
for(const bad of [
  bookingFile([...simple,"RRULE:FREQ=WEEKLY"]),
  ...["FREQ=DAILY;COUNT=3","FREQ=WEEKLY;COUNT=25","FREQ=WEEKLY;COUNT=1","FREQ=WEEKLY;COUNT=3;INTERVAL=0","FREQ=WEEKLY;COUNT=3;INTERVAL=5","FREQ=WEEKLY;COUNT=3;COUNT=4","FREQ=WEEKLY;COUNT=3;BYDAY=FR","FREQ=WEEKLY;COUNT=3;UNTIL=20270201T100000Z","FREQ=WEEKLY;COUNT=3;INTERVAL=1.5"].map(rule=>bookingFile([...simple,"RRULE:"+rule])),
  bookingFile([...simple,"RRULE:FREQ=WEEKLY;COUNT=24"],simple),
  bookingFile([...simple,"RRULE:FREQ=WEEKLY;COUNT=3","RRULE:FREQ=WEEKLY;COUNT=3"]),
  bookingFile([...simple,"RRULE:FREQ=WEEKLY;COUNT=3","EXDATE:20270108T090000Z"]),
  bookingFile(["DTSTART:20991225T090000Z","DTEND:20991225T100000Z","RRULE:FREQ=WEEKLY;COUNT=2"]), bookingFile([...simple,"RECURRENCE-ID:20270101T090000Z"]),
  bookingFile([...simple,"STATUS:CONFIRMED","STATUS:CONFIRMED"]),bookingFile([...simple,"MYSTERY:unsupported"]),bookingFile([...simple,"STATUS:CANCELLED"]),bookingFile([...simple,"STATUS:TENTATIVE"]),bookingFile([...simple,"TRANSP:TRANSPARENT"]),
  bookingFile([...simple,"DTEND:20270101T110000Z"]),bookingFile(simple.map(x=>x.startsWith("DTSTART")?"DTSTART;TZID=America/Los_Angeles:20270101T090000":x)),
  bookingFile(simple.map(x=>x.startsWith("DTEND")?"DTEND:20270101T100001Z":x)),
  bookingFile(simple.map(x=>x.startsWith("DTEND")?"DTEND:20270109T100000Z":x)),
  bookingFile(simple.filter(x=>!x.startsWith("DTEND"))),bookingFile(...Array(25).fill(simple)),
  bookingFile(simple).replace("VERSION:2.0","VERSION:2.0\r\nMETHOD:REQUEST"),bookingFile(simple).replace("VERSION:2.0","VERSION:2.0\r\nCALSCALE:UNKNOWN"),bookingFile([...simple,"BEGIN:VALARM","END:VALARM"]),bookingFile([...simple,"COMMENT:"+"x".repeat(65536)])
])assert.throws(()=>parseBookings(bad));
console.log("Local one-off UTC booking import: exact windows, metadata privacy and unsupported calendar denial passed.");

const recurring=parseBookings(bookingFile([...simple,"RRULE:COUNT=3;INTERVAL=2;FREQ=WEEKLY"]));
assert.deepEqual(recurring,[0,14,28].map(days=>({start:t("09:00")+days*86400,end:t("10:00")+days*86400})));
assert.equal(parseBookings(bookingFile([...simple,"RRULE:FREQ=WEEKLY;COUNT=24"])).length,24);
assert.equal(parseBookings(bookingFile([...simple,"RRULE:FREQ=WEEKLY;COUNT=2"])).length,2);
assert(!JSON.stringify(recurring).includes("private"));
const dst=parseBookings(bookingFile(["DTSTART:20270307T170000Z","DTEND:20270307T180000Z","RRULE:FREQ=WEEKLY;COUNT=3"]));
assert.equal(dst[1].start-dst[0].start,604800);
assert.equal(new Date(dst[1].start*1000).toISOString(),"2027-03-14T17:00:00.000Z");
console.log("Finite UTC weekly expansion: interval, cap, DST stability, privacy and exception denial passed.");
