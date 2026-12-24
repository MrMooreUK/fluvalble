// HA installs its scoped-element registry before defining its application shell.
// Defining against the earlier native registry leaves picker metadata pointing
// to an element that the final registry cannot resolve.
function registerFluvalScheduleCard() {
// The light screen of the FluvalConnect app, drawn anew: no artwork of the app is used.
// A theme can override every colour as --fluval-<name>.
const COLOURS={
  page:'#080c1f',text:'#fff',link:'#6fb1ff',muted:'#b4bfe3',error:'#ffb4a9',
  'active-1':'#287be0','active-2':'#08b3f7','active-3':'#29e6e3','active-border':'#ffffff33',
  'tabs-1':'#212a4a','tabs-2':'#141c3b','tabs-3':'#0d1122',
  'chart-1':'#33416e','chart-2':'#0b0e1b',grid:'#9e9e9e',now:'#00c853',
  'settings-1':'#0b0e1b','settings-2':'#3b4b7d',
  'tile-1':'#33416e','tile-2':'#0b0f1c','preset-1':'#1b2441','preset-2':'#0c101e',
  'weather-1':'#253054','bar-1':'#28345a','bar-2':'#070916','footer-1':'#101628','footer-2':'#232d4e',
  'dialog-1':'#33416e','dialog-2':'#242e4f','dialog-3':'#0b0f1d','button-1':'#2b375d','button-2':'#101525',
  field:'#0d101d','field-border':'#202a4d','row-2':'#090c17',
  accent:'#238bf8',track:'#202949',thumb:'#22dce7',ring:'#354984',line:'#3b4b7d',point:'#455486',disc:'#0b0f1c',
  'power-1':'#7df29a','power-2':'#12a43c',danger:'#d5423c',
  pink:'#c51162',cyan:'#00b8d4',blue:'#2962ff',purple:'#aa00ff','cold-white':'#c3c9ff',white:'#fff',
  'warm-white':'#ffb969',red:'#d50000',green:'#00c853',channel:'#8c97bd',
};
const CHANNELS={Pink:'pink',Cyan:'cyan',Blue:'blue',Purple:'purple','Cold White':'cold-white',White:'white','Pure White':'white','Warm White':'warm-white',Red:'red',Green:'green'};
const css=`
:host{display:block;${Object.entries(COLOURS).map(([name,value])=>`--_${name}:var(--fluval-${name},${value})`).join(';')};
 --active:linear-gradient(to top,var(--_active-1),var(--_active-2),var(--_active-3));--diagonal:linear-gradient(to top left,var(--_active-1),var(--_active-2),var(--_active-3))}
*{box-sizing:border-box}
ha-card{display:block;overflow:hidden;background:var(--_page);border:0;border-radius:var(--ha-card-border-radius,16px)}
.page,dialog{color:var(--_text);font-family:Roboto,var(--paper-font-body1_-_font-family,Arial),sans-serif;font-size:14px;line-height:1.3}
.page{max-width:420px;margin:0 auto;padding:18px 0 22px}
button,input{font:inherit;color:inherit}
button{border:0;padding:0;background:none;cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
button:disabled{cursor:default;opacity:.55}
:focus-visible{outline:2px solid var(--_text);outline-offset:2px}:focus:not(:focus-visible){outline:none}
svg{display:block;overflow:visible}
h2,h3,p{margin:0}fieldset{border:0;margin:0;padding:0;min-width:0}
header{display:grid;grid-template-columns:40px minmax(0,1fr) 40px;gap:8px;align-items:center;padding:0 15px}
h2{grid-column:2;font-size:20px;font-weight:700;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.round{width:40px;height:40px;border-radius:50%;display:grid;place-items:center;background:linear-gradient(var(--_preset-1),var(--_preset-1),var(--_preset-2))}
.round:active:enabled{background:linear-gradient(var(--_active-3),var(--_active-2),var(--_active-1))}
.busy .round svg{animation:turn 1s linear infinite}@keyframes turn{to{transform:rotate(360deg)}}
.tabs{display:flex;height:40px;margin:20px 29px 0;border-radius:24px;background:linear-gradient(to right,var(--_tabs-1),var(--_tabs-2),var(--_tabs-3));box-shadow:inset 0 0 0 1px var(--_tabs-1)}
.tabs button{flex:1;border-radius:24px;font-size:16px}
.on,.primary,.tabs [aria-pressed=true]{background:var(--active);box-shadow:inset 0 0 0 1px var(--_active-border)}
.on,.primary,[aria-pressed=true],.tile:active:enabled{text-shadow:0 0 3px #001a4d,0 1px 2px #001a4d}
.tabs button:disabled{opacity:1}
.status{min-height:18px;margin:10px 19px 0;font-size:13px;text-align:center;color:var(--_muted)}.failed{color:var(--_error)}
.empty{padding:34px 30px;text-align:center;line-height:1.6}
.dial{position:relative;width:min(var(--width),100%);margin:0 auto}
.ring{border-radius:50%;touch-action:none;cursor:pointer}.ring[aria-disabled=true]{cursor:default}
.dial path{fill:none}.track{stroke:var(--_track)}.fill{stroke:var(--_accent)}
.knob{fill:var(--_text)}.core{fill:var(--_thumb)}.held .knob{r:17px}.held .core{r:12.8px}
.percent{position:absolute;left:50%;top:var(--middle);width:58%;aspect-ratio:1;border-radius:50%;transform:translate(-50%,-50%);display:flex;flex-direction:column;align-items:center;justify-content:center}
.percent b{font-size:45px;font-weight:400;line-height:1.1}.percent span{font-size:12px;color:var(--_muted)}
.power{position:absolute;bottom:0;left:50%;margin-left:-27px;width:54px;height:54px;border-radius:50%;display:grid;place-items:center;background:radial-gradient(circle at 50% 20%,var(--_button-1),var(--_button-2) 75%);box-shadow:inset 0 0 0 1px var(--_dialog-1)}
.power[aria-pressed=true]{background:radial-gradient(circle at 50% 15%,var(--_power-1),var(--_power-2) 70%);box-shadow:none}.power svg{filter:drop-shadow(0 1px 1px #0008)}
.dots{display:flex;justify-content:center;margin:10px 8px 0}
.dot{--d:28px;position:relative;flex:0 1 68px;min-width:40px;height:56px}
.dot i{position:absolute;left:50%;top:50%;width:var(--d);height:var(--d);margin:calc(var(--d)/-2);border-radius:50%;border:2px solid var(--_ring);padding:2px;background:var(--channel) content-box}
.dot[aria-pressed=true] i{top:calc(var(--d)/2);border-color:var(--_text)}
.dot[aria-pressed=true]::before{content:'';position:absolute;left:50%;margin-left:calc(var(--d)/-2);width:var(--d);top:calc(var(--d)/2);bottom:7px;background:linear-gradient(var(--channel),transparent)}
dialog .dots{margin:27px 0 0}dialog .dot{--d:18px;flex-basis:44px;height:40px}
.presets{display:flex;gap:16px;margin:10px 20px 0}
.presets button{flex:1;height:58px;border-radius:12px;font-size:18px;font-weight:700;background:linear-gradient(to bottom right,var(--_preset-1),var(--_preset-1),var(--_preset-2));box-shadow:inset 0 0 0 1px var(--_preset-1);user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
.presets button[aria-pressed=true]{background:var(--diagonal);box-shadow:none}
.link{display:block;min-height:40px;margin:4px auto 0;padding:0 14px;font-size:13px;color:var(--_link)}
.weather{margin:16px 12px 0;padding:8px 10px;border-radius:12px;background:linear-gradient(var(--_weather-1),var(--_page));box-shadow:inset 0 0 0 1px var(--_weather-1)}
.effects{display:grid;grid-template-columns:repeat(6,minmax(0,49px));justify-content:space-between}.few{grid-template-columns:repeat(4,56px);justify-content:center;gap:6px 24px;padding:6px 0}
.effects button{aspect-ratio:1;border-radius:50%;display:grid;place-items:center;border:1px solid transparent}.effects button[aria-pressed=true]{border-color:var(--_text)}
.effects svg{width:88%;height:88%}
.name{margin-top:12px;text-align:center;font-size:16px;overflow-wrap:anywhere;padding:0 19px}
.chart{margin:12px 19px 0;padding:14px 11px 12px;min-height:210px;border-radius:16px 16px 0 0;background:linear-gradient(var(--_chart-1),var(--_chart-2));box-shadow:inset 0 0 0 1px var(--_chart-1)}
.plot{position:relative;height:120px;margin:0 6px 0 36px}.plot svg{position:absolute;inset:0;width:100%;height:100%;overflow:hidden}
.plot .y{position:absolute;right:100%;margin-right:5px;transform:translateY(-50%)}.plot .x{position:absolute;top:100%;margin-top:3px;transform:translateX(-50%)}.y,.x{font-size:11px;line-height:1}
.plot line{stroke:var(--_grid);stroke-width:.75px;stroke-dasharray:3.3px 3.3px;vector-effect:non-scaling-stroke}.plot polyline{fill:none;stroke-width:1px;vector-effect:non-scaling-stroke}
.now{position:absolute;top:0;bottom:0;width:1px;background:var(--_now);box-shadow:0 0 3px var(--_now)}
.legend{display:flex;margin-top:30px;font-size:11px;line-height:1.15}.legend span{flex:1 1 0;display:flex;align-items:center;justify-content:center;gap:3px}
.swatch{flex:none;width:11px;height:11px;border-radius:50%;background:var(--channel);border:.5px solid var(--_text)}.levels .swatch{width:8px;height:8px}
.settings{margin:15px 19px 0;padding:18px 8px 20px;border-radius:0 0 16px 16px;background:linear-gradient(var(--_settings-1),var(--_settings-2));box-shadow:inset 0 0 0 1px var(--_settings-2)}
.pair,.trio{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}.trio{grid-template-columns:repeat(auto-fit,minmax(80px,1fr));gap:11px}
.pair{padding-bottom:19px;margin-bottom:18px;border-bottom:1px solid;border-image:linear-gradient(to right,transparent,var(--_point),transparent) 1}
.tile{border-radius:12px;padding:9px 7px;min-height:78px;text-align:left;background:linear-gradient(to bottom right,var(--_tile-1),var(--_tile-2));box-shadow:inset 0 0 0 1px var(--_tile-1);display:flex;flex-direction:column;gap:7px}
.tile:active:enabled{background:var(--diagonal);box-shadow:none}
.pair .tile{min-height:90px;padding:10px 8px 10px 11px;gap:9px}.tile b{display:flex;align-items:center;gap:4px;font-size:12px}.tile>span:last-child{font-size:11px}.trio .tile>span:last-child{text-align:center;width:100%}
.disc{flex:none;width:27px;height:27px;border-radius:50%;background:var(--_disc);display:grid;place-items:center}
.levels{display:grid;grid-template-columns:repeat(auto-fill,minmax(38px,1fr));gap:4px 2px;width:100%}.levels span{display:flex;align-items:center;gap:2px;font-size:11px}
.bar{display:flex;height:66px;margin:15px 19px 0;border-radius:30px;overflow:hidden;background:linear-gradient(var(--_bar-1),var(--_bar-2));box-shadow:inset 0 0 0 1px var(--_bar-1)}
.bar button{flex:1 1 0;min-width:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;font-size:11px;line-height:1.15}.bar button:focus-visible{outline-offset:-4px;border-radius:30px}
.bar button:nth-child(4){border-left:5px solid var(--_page)}.bar .disc{width:29px;height:29px}.bar .active .disc{background:linear-gradient(var(--_active-3),var(--_active-1))}
.chips{display:flex;gap:3px}.chips i{font-style:normal;border:1px solid;border-radius:6px;padding:0 3px}
.list{margin:10px 19px 0;border-radius:0 0 16px 16px;overflow:hidden;background:linear-gradient(var(--_settings-1),var(--_settings-2));box-shadow:inset 0 0 0 1px var(--_settings-2)}
.count{padding:12px 8px 10px;text-align:center}.row{display:flex;align-items:center}
.arrow{flex:none;width:40px;height:128px;display:grid;place-items:center}.arrow:focus-visible{outline-offset:-3px}
.points{flex:1;display:flex;gap:2px;overflow-x:auto;scrollbar-width:none;padding:3px 0 10px;scroll-snap-type:x proximity}.points::-webkit-scrollbar{display:none}
.point{position:relative;flex:none;width:58px;min-height:132px;margin-bottom:4px;padding:8px 0 14px;border-radius:9px;box-shadow:inset 0 0 0 1px var(--_point);display:flex;flex-direction:column;align-items:center;gap:2px;font-size:11px;scroll-snap-align:start;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
.point:focus-visible{outline-offset:-2px}.point b{display:flex;align-items:center;gap:2px;font-size:13px;font-weight:400;margin-bottom:7px}.point span{display:flex;align-items:center;gap:3px;width:40px}
.point em{position:absolute;bottom:-5px;font-style:normal;font-size:12px;line-height:14px;width:21px;text-align:center;border-radius:4px;background:var(--_point)}
.footer{display:flex;justify-content:space-between;align-items:center;height:68px;padding:0 46px;margin-top:10px;background:linear-gradient(var(--_footer-1),var(--_footer-2))}
.big{width:48px;height:48px;border-radius:50%;display:grid;place-items:center;background:linear-gradient(var(--_point),var(--_chart-1))}.big:active:enabled{background:var(--active)}
dialog{width:min(352px,calc(100vw - 32px));max-height:calc(100dvh - 24px);margin:auto;padding:0;overflow:auto;border:1px solid var(--_dialog-1);border-radius:12px;background:linear-gradient(var(--_dialog-1),var(--_dialog-2),var(--_dialog-3))}
dialog::backdrop{background:rgb(0 0 0/.5)}
dialog form{position:relative;padding:28px 22px 26px}h3{display:flex;align-items:center;justify-content:center;gap:7px;font-size:20px;font-weight:700;text-align:center;overflow-wrap:anywhere}h3:focus{outline:none}
.close{position:absolute;right:8px;top:8px;width:40px;height:40px;display:grid;place-items:center}
.content{margin-top:20px}.content .dial{margin-top:20px}
.message{margin:14px 0 0;font-size:13px;text-align:center}.message:empty{display:none}
.buttons{display:flex;gap:28px;margin-top:26px}.buttons button{flex:1;min-height:40px;border-radius:24px;font-size:16px;padding:0 8px}
.secondary{background:linear-gradient(var(--_button-1),var(--_button-2));box-shadow:inset 0 0 0 1px var(--_dialog-1)}
.field{display:block;margin:0 18px 16px;font-size:16px}
input[type=time],input[type=number],input[type=text]{display:block;width:100%;height:40px;margin-top:7px;padding:0 12px;text-align:center;font-size:16px;color-scheme:dark;background:var(--_field);border:1px solid var(--_field-border);border-radius:16px;-webkit-appearance:none;appearance:none}
input::-webkit-date-and-time-value{text-align:center}
.hint{font-size:13px;line-height:1.5;color:var(--_muted);text-align:center}.when{font-size:18px;text-align:center;color:var(--_link)}.text{font-size:17px;text-align:center;overflow-wrap:anywhere}
.switch{flex:none;width:52px;height:40px;display:grid;place-items:center}.switch i{position:relative;width:41px;height:20px;border-radius:12px;border:1px solid var(--_text);background:var(--_field)}
.switch i::after{content:'';position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:var(--_danger)}.switch[aria-checked=true] i{background:var(--_accent)}.switch[aria-checked=true] i::after{left:23px;background:var(--_text)}
.head{display:flex;align-items:center;justify-content:space-between;margin:20px 5px 0;font-size:18px;font-weight:700}.head.first{margin-top:0}
.frame{margin-top:12px;padding:10px 6px;border:1px solid var(--_line);border-radius:18px}.frame .effects{grid-template-columns:repeat(6,minmax(0,42px))}.frame .few{grid-template-columns:repeat(4,42px);gap:6px 16px}.frame p{margin-top:8px}
.days{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;margin-top:12px}.days button{height:40px;border-radius:6px;font-size:12px;color:var(--_muted);border:1px solid var(--_line)}.days [aria-pressed=true]{color:var(--_text);border-color:var(--_accent);background:color-mix(in srgb,var(--_accent) 40%,transparent)}
.span{display:flex;align-items:flex-end;gap:4px;margin-top:12px}.span label{flex:1;min-width:0}.span>i{flex:none;width:12px;height:2px;margin-bottom:19px;background:var(--_line)}
.profile{display:flex;align-items:center;gap:10px;min-height:40px;margin-bottom:10px;padding:4px 18px;border:1px solid var(--_line);border-radius:20px;font-size:16px;cursor:pointer}.profile span{flex:1;min-width:0;overflow-wrap:anywhere}.profile small{font-size:12px;color:var(--_muted)}.profile input{width:18px;height:18px;margin:0;accent-color:var(--_accent)}.profile:has(:checked){border-color:var(--_accent)}
.entry{margin-bottom:12px;padding:8px;border-radius:12px;background:linear-gradient(var(--_tile-1),var(--_row-2));box-shadow:inset 0 0 0 1px var(--_tile-1)}
.entry .row{gap:8px}.entry .number{flex:none;width:38px;height:38px;border-radius:50%;display:grid;place-items:center;font-size:18px;font-weight:700;background:var(--_disc)}.entry .row>b{flex:1;font-size:16px;font-weight:400}.entry .levels{margin:8px 4px 2px}
.bin{flex:none;width:40px;height:40px;display:grid;place-items:center}.bin i{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;background:var(--_active-1)}.bin:active:enabled i{background:var(--_danger)}
.window{flex:1;min-width:0;display:grid;grid-template-columns:44px minmax(0,1fr);gap:4px 8px;align-items:center;text-align:left;font-size:18px}.window>span{grid-row:span 2}.week{display:flex;gap:3px}.week i{width:20px;height:20px;border-radius:50%;display:grid;place-items:center;font-style:normal;font-size:11px;color:var(--_muted);background:linear-gradient(var(--_button-1),var(--_button-2))}.week .on{color:var(--_text);font-weight:700;background:var(--active)}
.add{width:47px;height:47px;margin:4px auto 0;display:grid;place-items:center;border-radius:50%;background:linear-gradient(var(--_active-3),var(--_active-2),var(--_active-1))}
.choices{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:16px}.choices button{min-height:48px;border-radius:12px;font-weight:700}
@media(max-width:370px){.tabs{margin-inline:14px}.chart,.settings,.list,.bar,.status{margin-inline:8px}.presets{gap:10px;margin-inline:12px}.pair{gap:8px}.trio{gap:6px}.tile{padding-inline:4px}.tile b{gap:2px}.trio .disc{width:22px;height:22px}.dots{margin-inline:0}dialog form{padding-inline:14px}.field{margin-inline:6px}.days{grid-template-columns:repeat(4,1fr)}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
`;
// Own drawings on a 24 x 24 grid.
const stroke=content=>`<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${content}</g>`;
const RAYS='<path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M18.4 5.6 17 7M7 17l-1.4 1.4"/>';
const ICONS={
  reload:stroke('<path d="M19 12a7 7 0 1 1-2.1-5M19 4v4h-4"/>'),
  power:stroke('<path d="M12 4v8M7.5 6.8a7 7 0 1 0 9 0"/>'),
  day:stroke('<circle cx="12" cy="12" r="4"/>'+RAYS),
  night:stroke('<path d="M18 14.5A7 7 0 1 1 10 5a5.6 5.6 0 0 0 8 9.500z"/><path d="M17 5v3M15.500 6.500h3"/>'),
  sunrise:stroke('<path d="M4 18h16M7.500 15a4.500 4.500 0 0 1 9 0M12 7V4M10.500 5.500 12 4l1.500 1.500M5 10l1.400 1M19 10l-1.400 1"/>'),
  sunset:stroke('<path d="M4 18h16M7.500 15a4.500 4.500 0 0 1 9 0M12 4v3M10.500 5.500 12 7l1.500-1.500M5 10l1.400 1M19 10l-1.400 1"/>'),
  sleep:stroke('<path d="M16.500 16A7 7 0 1 1 9 6a5.600 5.600 0 0 0 7.500 10zM14.500 5H19l-4.500 5H19"/>'),
  export:stroke('<path d="M8 11H6v8h12v-8h-2M12 14V4M9 7l3-3 3 3"/>'),
  save:stroke('<path d="M7 18a4 4 0 0 1-.500-7.900A5.500 5.500 0 0 1 17 9.500 4.300 4.300 0 0 1 17 18zM9.500 13.500l2 2 3.500-3.500"/>'),
  play:'<path fill="currentColor" d="M9 6.500v11l9-5.500z"/>',
  stop:'<path fill="currentColor" d="M8 7h3v10H8zM13 7h3v10h-3z"/>',
  dynamic:stroke('<circle cx="12" cy="12" r="7.500" stroke-dasharray="3.200 2.690" stroke-width="2.400"/>'),
  plus:stroke('<path d="M12 5v14M5 12h14"/>'),
  edit:stroke('<path d="M5 19l1-4L15.500 5.500l3 3L9 18zM14 19h5"/>'),
  bin:stroke('<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12M10.500 10.500v5M13.500 10.500v5"/>'),
  left:stroke('<circle cx="12" cy="12" r="9"/><path d="M13.500 8 9.500 12l4 4"/>'),
  right:stroke('<circle cx="12" cy="12" r="9"/><path d="M10.500 8l4 4-4 4"/>'),
  clock:stroke('<circle cx="12" cy="13" r="7"/><path d="M12 9.500V13l2.500 1.500M5 5.500 7 4M19 5.500 17 4"/>'),
  close:stroke('<path d="M6 6l12 12M18 6 6 18"/>'),
};
const sun=(x,y,r)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="#d9f3ff"/><circle cx="${x}" cy="${y}" r="${r+2.4}" fill="none" stroke="#d9f3ff" stroke-width="1.800" stroke-dasharray="1.200 ${(2*Math.PI*(r+2.4)/8-1.2).toFixed(3)}"/>`;
const cloud=(x,y,size,colour='#5aa9f8')=>`<path transform="translate(${x} ${y}) scale(${size})" fill="${colour}" d="M4 12a4 4 0 0 1-.300-8A5.500 5.500 0 0 1 14 3.200 4.500 4.500 0 0 1 14.500 12z"/>`;
const bolt=(x,y)=>`<path transform="translate(${x} ${y})" fill="#fff" d="M3 0 0 5h2L1.200 9 5 3.600H2.800L4.400 0z"/>`;
const crescent=(x,y,size)=>`<path transform="translate(${x} ${y}) scale(${size})" fill="#cfe4ff" d="M11 10.500A7 7 0 1 1 5.500 0a5.800 5.800 0 0 0 5.500 10.500z"/>`;
// In the order of the app's tiles.
const WEATHER={
  'Full moon':'<circle cx="12" cy="12" r="8" fill="#cfe4ff"/><g fill="#9dbfe8"><circle cx="9" cy="9.500" r="1.800"/><circle cx="14.500" cy="13" r="2.300"/><circle cx="9.500" cy="15.500" r="1.200"/></g>',
  'Half moon':'<circle cx="11" cy="10" r="7" fill="#cfe4ff"/>'+cloud(7,10,.8),
  'Crescent moon':crescent(6,5,1.15),
  'Mostly sunny':sun(11,10.5,4.6)+cloud(12.5,14,.5),
  'Partly sunny':sun(10,9.5,4.2)+cloud(9.5,11.5,.7),
  'Partly cloudy':sun(9,9,3.6)+cloud(6,9.5,.9),
  'Mostly cloudy':sun(15.5,7.500,2.8)+cloud(2.5,6.5,1.1),
  Thunderstorm:cloud(8,3,.75,'#a9d3ff')+cloud(2.500,5.500,.95)+bolt(6,14)+bolt(12,14),
  Lightning:cloud(3,4,1.05)+bolt(9.500,14),
  'Sun and lightning':sun(9,8,3.200)+cloud(6,7.500,.9)+bolt(11,15.500),
  'Colour cycle':['pink','red','warm-white','green','cyan','blue'].map((name,i)=>`<circle cx="12" cy="12" r="7" pathLength="60" fill="none" style="stroke:var(--_${name})" stroke-width="4" stroke-dasharray="9 51" stroke-dashoffset="${-10*i}"/>`).join(''),
};
const DAYS=['sunday','monday','tuesday','wednesday','thursday','friday','saturday'];
const capital=word=>word[0].toUpperCase()+word.slice(1);
// The light's modes: tab text, full name, and the schedule each one runs.
const MODES={manual:['Man','Manual'],automatic:['Auto','Automatic','auto'],professional:['Pro','Professional','professional']};
const canonical=value=>JSON.stringify(value,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?Object.fromEntries(Object.entries(v).sort()):v);
const same=(a,b)=>canonical(a)===canonical(b);
// The mix each light's dial dimmed, per config entry: a popup is a new card every time it opens.
const mixes={};
const clock=minute=>({hour:Math.floor(minute/60),minute:minute%60});
const minutes=value=>value.hour*60+value.minute;
const format=minute=>String(Math.floor(minute/60)).padStart(2,'0')+':'+String(minute%60).padStart(2,'0');
const parse=value=>{const [h,m]=value.split(':').map(Number);return h*60+m;};
const element=(parent,tag,className='',text='')=>{const el=document.createElement(tag);el.className=className;el.textContent=text;parent.append(el);return el;};
// markup is always built from the constants and numbers in this file.
const drawing=(parent,width,height,markup)=>{const el=document.createElementNS('http://www.w3.org/2000/svg','svg');el.setAttribute('viewBox',`0 0 ${width} ${height}`);el.setAttribute('aria-hidden','true');el.innerHTML=markup;parent.append(el);return el;};
const icon=(parent,name,size=20)=>{const el=drawing(parent,24,24,ICONS[name]);el.style.width=el.style.height=size+'px';return el;};
const weather=(parent,name)=>drawing(parent,24,24,WEATHER[name]||ICONS.dynamic);
const colour=(el,name)=>{el.style.setProperty('--channel',`var(--_${CHANNELS[name]||'channel'})`);return el;};
// Sunrise is stored by its start, sunset by its end.
const ramp=(auto,name)=>{const at=minutes(auto[name]),length=auto[name].ramp;return name==='sunrise'?[at,(at+length)%1440]:[(at-length+1440)%1440,at];};
const levelsOf=(point,count)=>Array.from({length:count},(_,i)=>point['channel_'+(i+1)]);
// Points in the order of the day, which may pass midnight, as a line from 00:00 to 24:00.
const dayLine=points=>{
  const breaks=points.map(([minute],i)=>i).filter(i=>points[i][0]<points.at(i-1)[0]);
  if(breaks.length>1)return [];
  const day=[...points.slice(breaks[0]||0),...points.slice(0,breaks[0]||0)],[first,a]=day[0],[last,b]=day.at(-1),gap=first+1440-last;
  const edge=gap?b+(a-b)*(1440-last)/gap:a;
  return [[0,edge],...day,[1440,edge]];
};
const autoLines=auto=>auto.day_levels.map((day,i)=>{
  const night=auto.night_levels[i],[rise,risen]=ramp(auto,'sunrise'),[fall,fallen]=ramp(auto,'sunset');
  const points=[[rise,auto.sleep?0:night],[risen,day],[fall,day],[fallen,night]];
  if(auto.sleep)points.push([minutes(auto.sleep),night],[minutes(auto.sleep),0]);
  return dayLine(points);
});

class FluvalScheduleColours extends HTMLElement {
  constructor(){
    super();this.attachShadow({mode:'open'});this.dialogs=[];this.loadGeneration=0;
    element(this.shadowRoot,'style','',css);
    this.page=element(element(this.shadowRoot,'ha-card'),'div','page');
    const header=element(this.page,'header');this.heading=element(header,'h2');
    this.reload=this.iconButton(header,'reload','Reload',()=>this.load(true),'round');
    this.tabs=element(this.page,'div','tabs');this.tabs.setAttribute('role','group');this.tabs.setAttribute('aria-label','Mode of the light');
    this.status=element(this.page,'p','status');this.status.tabIndex=-1;
    this.body=element(this.page,'div');
    this.reset();
  }
  // raw holds what the light reported last: auto, professional and effects.
  reset(){
    clearTimeout(this.keyTimer);this.endPreview();this.closeDialogs();
    Object.assign(this,{busy:'',message:'',failed:false,fixture:null,library:null,raw:{},mode:'manual',seenMode:undefined,channel:null,sent:null,preset:null,point:null,chosen:null,adjusting:null});
  }
  setConfig(config){const changed=this.entry!==config.entry_id;this.config=config;this.entry=config.entry_id;if(changed){this.started=false;this.loadGeneration++;this.reset();}this.render();if(changed&&this._hass&&this.entry){this.started=true;this.load();}}
  set hass(value){
    const before=this._hass;this._hass=value;
    if(!this.started&&this.entry){this.started=true;this.load();return;}
    if(!this.fixture||this.shown(before)===this.shown(value))return;
    if(!this.adjusting)this.render();
    this.follow();
  }
  closeDialogs(){for(const dialog of [...this.dialogs].reverse())dialog.close();}
  // A dial that is about to be removed gives up its change: the light may have moved on, and nothing may be sent for it.
  drop(root){if(root.contains(this.adjusting)){clearTimeout(this.keyTimer);this.adjusting=null;}}
  // The card can be put back, when a dashboard rearranges itself for example: it must not still offer Stop then.
  disconnectedCallback(){this.endPreview();this.closeDialogs();this.render();}
  static getConfigElement(){return document.createElement('fluval-schedule-colours-editor');}
  static getStubConfig(){return {type:'custom:fluval-schedule-colours'};}
  getCardSize(){return 10;}

  // --- Home Assistant's side: entity states and requests
  get entities(){return this.fixture?.entities||{channels:[],presets:[]};}
  // What the card shows of the entities. A redraw for anything else could cut off a press.
  shown(hass){
    const {light,mode,channels}=this.entities;
    return JSON.stringify([light,mode,...channels].map(id=>{const state=hass?.states?.[id];return [state?.state,state?.attributes?.effect,state?.attributes?.effect_list];}));
  }
  state(id){return this._hass?.states?.[id];}
  // null: Home Assistant shows no level, for example because the number entity is disabled.
  levels(){return this.sent||this.fixture.channels.map((_,i)=>{const value=parseFloat(this.state(this.entities.channels[i])?.state);return Number.isNaN(value)?null:Math.round(value);});}
  // The tab follows the mode of the light, also when it is changed elsewhere.
  async follow(){
    const mode=this.state(this.entities.mode)?.state;
    if(this.busy||!Object.hasOwn(MODES,mode)||mode===this.seenMode)return;
    this.seenMode=mode;if(mode===this.mode)return;
    const error=this.failed&&this.message,open=this.dialogs.length;
    if(await this.load()&&(error||open))this.tell(error||'The light is now in '+MODES[this.mode][1]+' mode.',Boolean(error));
  }
  async run(request,apply=()=>'',busy='Working…'){
    const generation=this.loadGeneration,focused=this.focusKey();let message,failed=false;
    this.busy=busy;this.message='';this.failed=false;this.render();
    try{
      const result=await request();
      if(generation!==this.loadGeneration)return false;
      message=apply(result);
    }catch(error){if(generation!==this.loadGeneration)return false;failed=true;message=error.message||String(error);}
    Object.assign(this,{busy:'',sent:null,message:message||'',failed});this.render();
    // The button was disabled meanwhile, which drops the focus; the message takes it when the button is gone.
    if(focused&&document.activeElement===document.body)this.focusOn(focused)||(this.dialogs.at(-1)?.message||this.status).focus();
    this.follow();
    return !failed;
  }
  tell(message,failed=false){this.message=message;this.failed=failed;this.render();}
  get surface(){return this.dialogs.at(-1)?.el||this.page;}
  focusKey(){return this.shadowRoot.activeElement?.dataset.key;}
  focusOn(key){[...this.surface.querySelectorAll('[data-key]')].find(el=>el.dataset.key===key)?.focus();return this.focusKey();}
  load(refresh=false){
    this.loadGeneration++;
    // The timed effects can arrive after the active schedule; the light is asked for both.
    return this.run(()=>this.request({type:'fluvalble/get_schedule',entry_id:this.entry,refresh,schedule:'effects'},refresh?35000:10000),data=>{
      const mode=data.fixture.mode||'manual';// What is open belongs to the mode the light has left.
      if(mode!==this.mode){this.endPreview();this.closeDialogs();}
      Object.assign(this,{fixture:data.fixture,library:data.library,raw:data.colour_editor,mode,mix:mixes[this.entry]??={}});
      if(refresh&&!data.refresh_ok)throw Error('Could not read the light. Check its connection and try Reload.');
    },'Reading…');
  }
  request(message,timeout){
    let timer;return Promise.race([this._hass.callWS(message),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('The fixture request timed out. Try Reload when the light is available.')),timeout);})]).finally(()=>clearTimeout(timer));
  }
  async call(domain,service,data){
    const states=()=>this.shown(this._hass),before=states();
    await this._hass.callService(domain,service,data,undefined,false);
    // Home Assistant can deliver the new states just after its answer.
    let last=before;
    for(let i=0;i<10;i++){await new Promise(done=>setTimeout(done,50));const now=states();if(now!==before&&now===last)break;last=now;}
  }
  action(service,message,data={}){return this.run(()=>this._hass.callService('fluvalble',service,{entry_id:this.entry,...data},undefined,false),()=>message);}
  // One change is written at once; baseline is what the light had when the change was made.
  async save(kind,value,note='',baseline=this.raw[kind]){
    const entry=this.entry;
    if(same(value,this.raw[kind])){this.tell('The light already has this.');return true;}
    const saved=await this.run(()=>this._hass.callWS({type:'fluvalble/save_schedule',entry_id:this.entry,schedule:kind,value,baseline}),({schedule})=>{
      this.raw[kind]=schedule;return 'Saved to the light.'+note;
    },'Saving…');
    // In all three cases the card may no longer show what the light has. A write without an answer may have been stored, so the light is read again;
    // after an answer Home Assistant already has what the light reported, and a dialog stays open to save again.
    const [unread,unsure,changed]=['Write sent','Fixture readback','Schedule changed'].map(text=>this.message.startsWith(text));
    if(!saved&&(unread||unsure||changed)){
      if(!unsure)this.closeDialogs();
      const read=await this.load(unread);
      if(entry===this.entry&&(read||unread))this.tell(!read?'The light did not confirm the change and could not be read again. The change may be stored; press Reload.':unread?'The light did not confirm the change. The card now shows what the light has stored; check it.':unsure?'The light did not confirm the change. The card shows what the light has stored; you can save again.':'The light had another schedule than the card showed, so nothing was written. The card now shows the light’s schedule; check it before you change it again.',true);
      if(!unsure)this.status.focus();
    }
    return saved;
  }
  async setMode(mode){
    if(mode===this.mode)return;
    const id=this.entities.mode;
    if(!this.state(id))return this.tell('The mode control of this light is not available in Home Assistant.',true);
    this.seenMode=mode;
    if(!await this.run(()=>this._hass.callService('select','select_option',{entity_id:id,option:mode},undefined,false),undefined,'Changing the mode…'))return;
    // The answer names the mode the light really has.
    if(await this.load()&&this.mode!==mode)this.tell('The light stayed in '+MODES[this.mode][1]+' mode. Try again.',true);
  }
  setLevels(levels){
    this.sent=levels;this.preset=null;
    return this.run(()=>this.call('fluvalble','set_channels',{entry_id:this.entry,...Object.fromEntries(levels.map((level,i)=>['channel_'+(i+1),level]).filter(([,level],i)=>level!==null&&(this.channel===null||i===this.channel)))}));
  }
  isOn(){
    if(this.state(this.entities.light)?.state!=='off')return true;
    this.tell('Light is turned off. Please turn it on first.',true);return false;
  }
  async recallPreset(slot){
    if(this.isOn()&&await this.run(()=>this.call('fluvalble','recall_manual_preset',{entry_id:this.entry,slot}))){this.preset={slot,levels:this.levels()};this.render();}
  }
  async savePreset(slot){
    if(!this.isOn()||!await this.action('save_manual_preset','P'+slot+' saved.',{slot}))return false;
    this.preset={slot,levels:this.levels()};this.render();return true;
  }

  // --- Building blocks
  button(parent,text,handler,className='',key=text){
    const el=element(parent,'button',className,text);el.type='button';el.dataset.key=key;
    // Safari does not focus a button that is clicked, and the focus has to come back here.
    el.onclick=()=>{el.focus();handler();};return el;
  }
  iconButton(parent,name,label,handler,className,size=20){
    const el=this.button(parent,'',handler,className,label);el.setAttribute('aria-label',label);el.title=label;icon(el,name,size);return el;
  }
  // A long press has its own action; a redraw or leaving the button cancels it.
  hold(el,action){
    let held=false;const click=el.onclick;
    el.onpointerdown=event=>{held=false;clearTimeout(this.holdTimer);if(event.button===0)this.holdTimer=setTimeout(()=>{held=true;action();},600);};
    el.onpointerup=el.onpointerleave=el.onpointercancel=()=>clearTimeout(this.holdTimer);
    el.oncontextmenu=event=>event.preventDefault();
    el.onclick=()=>{if(!held)click();held=false;};
  }
  toggle(parent,label,checked,onchange){
    const el=this.button(parent,'',()=>onchange(el.getAttribute('aria-checked')!=='true'),'switch',label);element(el,'i');
    el.setAttribute('role','switch');el.setAttribute('aria-label',label);el.setAttribute('aria-checked',String(checked));return el;
  }
  time(parent,label,minute,wrapper='field'){
    const input=element(element(parent,'label',wrapper,label),'input');input.type='time';input.step=60;input.required=true;input.value=format(minute);input.dataset.key=label;return input;
  }
  percents(parent,levels){
    const box=element(parent,'span','levels');
    levels.forEach((level,i)=>{const name=this.fixture.channels[i],el=element(box,'span');el.title=name;colour(element(el,'i','swatch'),name);el.append(level+'%');});
    return this.fixture.channels.map((name,i)=>name+' '+levels[i]+'%').join(', ');
  }
  effectTiles(parent,options,chosen,onchoose){
    const names=[...Object.keys(WEATHER).filter(name=>options.includes(name)),...options.filter(name=>!WEATHER[name])];
    const box=element(parent,'div','effects'+(names.length<5?' few':''));box.setAttribute('role','group');box.setAttribute('aria-label','Weather effect');
    return names.map(name=>{
      const el=this.button(box,'',()=>onchoose(name),'',name);weather(el,name);el.title=name;el.setAttribute('aria-label',name);el.setAttribute('aria-pressed',String(name===chosen));return el;
    });
  }
  // The arc dial with its channel dots. levels is changed in place; onchange is called when the change is complete.
  mixer(parent,{size,height=size,levels,channel=null,mix={},allowed=()=>true,onselect=()=>{},onchange=()=>{}}){
    const names=this.fixture.channels,middle=size/2,radius=middle-10,degree=radius*Math.PI/180;
    const at=(r,angle)=>[middle+r*Math.cos((angle+135)*Math.PI/180),middle+r*Math.sin((angle+135)*Math.PI/180)];
    const arc=(r,angle)=>angle>0?`M${at(r,0)}A${r} ${r} 0 ${angle>180?1:0} 1 ${at(r,angle)}`:'';
    const box=element(parent,'div','dial');box.style.setProperty('--width',size+'px');box.style.setProperty('--middle',middle/height*100+'%');
    const ring=element(box,'div','ring');ring.tabIndex=0;ring.dataset.key='dial';ring.setAttribute('role','slider');ring.setAttribute('aria-label','Brightness');ring.setAttribute('aria-valuemin','0');ring.setAttribute('aria-valuemax','100');ring.setAttribute('aria-disabled',String(Boolean(this.busy)));
    const ticks=`stroke-width="10" stroke-dasharray="${degree} ${3*degree}"`;
    const svg=drawing(ring,size,height,`<path class="track" ${ticks} d="${arc(radius,269)}"/><path class="fill" ${ticks}/><path class="track" stroke-width="25" d="${arc(radius-25,270)}"/><path class="fill" stroke-width="25"/><g><circle class="knob" r="15"/><circle class="core" r="10.8"/></g>`);
    const [,litTicks,,filled]=svg.querySelectorAll('path'),thumb=svg.querySelector('g');
    const percent=this.button(box,'',()=>allowed()&&this.askPercent(value(),level=>{set(level);done();}),'percent','percent'),number=element(percent,'b'),target=element(percent,'span');
    const dots=element(parent,'div','dots');dots.setAttribute('role','group');dots.setAttribute('aria-label','Channels');
    const buttons=names.map((name,i)=>{const el=colour(this.button(dots,'',()=>{channel=channel===i?null:i;onselect(channel);update();},'dot','channel-'+(i+1)),name);element(el,'i');return el;});
    const value=()=>channel===null?Math.max(...levels.map(level=>level??0)):levels[channel]??0;
    // With no channel selected the mix is kept: every channel moves in proportion to the brightest one.
    // A low level rounds a mix away, so the mix from before is used for as long as the levels are still the ones this dial set.
    // At 0 the light switches off, and the dial that did it may turn it up again.
    let kept;
    const set=level=>{
      const from=mine()?before:[...levels];kept=channel===null?same(from,mix.sent)?mix.from:from:null;
      const top=kept&&Math.max(...kept.map(item=>item??0));
      if(!kept)levels[channel]=level;else if(!top)levels.fill(level);else kept.forEach((item,i)=>{levels[i]=item===null?null:Math.round(item*level/top);});
      update();
    };
    const done=()=>{if(kept)Object.assign(mix,{sent:[...levels],from:kept});onchange();};
    const update=()=>{
      const level=value(),known=channel===null?levels.some(item=>item!==null):levels[channel]!==null,name=channel===null?'All channels':names[channel];
      litTicks.setAttribute('d',arc(radius,Math.floor(level*.68)*4-3));filled.setAttribute('d',arc(radius-25,level*2.7));thumb.setAttribute('transform',`translate(${at(radius-24,level*2.7)})`);
      number.textContent=known?level+'%':'–';target.textContent=name;percent.setAttribute('aria-label','Enter percent: '+name+' '+number.textContent);
      ring.setAttribute('aria-valuenow',level);ring.setAttribute('aria-valuetext',name+' '+(known?level+'%':'not reported'));
      buttons.forEach((el,i)=>{el.setAttribute('aria-pressed',String(i===channel));el.setAttribute('aria-label',names[i]+' '+(levels[i]===null?'not reported':levels[i]+'%'));el.title=names[i];});
    };
    // Only one dial changes at a time; one that was redrawn or closed can no longer send.
    let before;const mine=()=>this.adjusting===ring;
    const start=()=>{if(this.busy||this.adjusting||!allowed())return false;before=[...levels];this.adjusting=ring;return true;};
    const finish=keep=>{
      if(!mine())return;
      clearTimeout(this.keyTimer);this.adjusting=null;box.classList.remove('held');
      if(keep&&!same(before,levels))return done();
      before.forEach((level,i)=>{levels[i]=level;});update();this.render();
    };
    const pointer=event=>{
      const area=ring.getBoundingClientRect(),scale=size/area.width,x=(event.clientX-area.left)*scale,y=(event.clientY-area.top)*scale;
      const angle=(Math.atan2(y-middle,x-middle)*180/Math.PI-135+720)%360,[tx,ty]=at(radius-24,value()*2.7);
      return {distance:Math.hypot(x-middle,y-middle),gap:angle>270,turn:angle>315?angle-360:angle,level:angle>315?0:Math.min(100,Math.round(angle/2.7)),near:Math.hypot(x-tx,y-ty)<=20};
    };
    ring.onpointerdown=event=>{
      const {distance,gap,level,near}=pointer(event);
      if(event.button||(!near&&(gap||distance<radius-45)))return;
      finish(true);if(!start())return;
      ring.setPointerCapture(event.pointerId);box.classList.add('held');
      // Touching the thumb alone changes nothing.
      let last=value();if(!near)set(last=level);
      // A jump of more than half the circle went the short way, through the gap: that is not a turn of the dial.
      ring.onpointermove=move=>{const {level:next,turn}=pointer(move);if(mine()&&next!==last&&Math.abs(turn-last*2.7)<180)set(last=next);};
    };
    ring.onpointerup=()=>{ring.onpointermove=null;finish(true);};ring.onpointercancel=()=>{ring.onpointermove=null;finish(false);};
    ring.onkeydown=event=>{
      const step={ArrowUp:1,ArrowRight:1,ArrowDown:-1,ArrowLeft:-1,PageUp:10,PageDown:-10,Home:-100,End:100}[event.key];
      if(event.key==='Enter')return finish(true);
      if(!step||event.ctrlKey||event.metaKey||event.altKey)return;
      event.preventDefault();if(!mine()&&!start())return;
      set(Math.max(0,Math.min(100,value()+step)));
      // Several key presses are one change.
      clearTimeout(this.keyTimer);this.keyTimer=setTimeout(()=>finish(true),600);
    };
    ring.onblur=()=>finish(true);
    update();return box;
  }
  chart(lines,label){
    const box=element(this.body,'div','chart'),plot=element(box,'div','plot');plot.setAttribute('role','img');plot.setAttribute('aria-label',label);
    for(let level=0;level<=100;level+=20)element(plot,'span','y',level+'%').style.top=(100-level)/101*100+'%';
    for(let hour=0;hour<=24;hour+=2)element(plot,'i','x',String(hour).padStart(2,'0')).style.cssText=`left:${hour/24*100}%;font-style:normal`;
    const names=this.fixture.channels,stop=(name,opacity,offset)=>`<stop offset="${offset}" style="stop-color:var(--_${CHANNELS[name]||'channel'})" stop-opacity="${opacity}"/>`;
    // The y axis runs from -1 to 100, and a fill fades over the whole height of the plot.
    const svg=drawing(plot,1440,101,'<defs>'+names.map((name,i)=>`<linearGradient id="fade-${i}" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="0" y2="101">${stop(name,.44,0)}${stop(name,0,1)}</linearGradient>`).join('')+'</defs>'
      +[0,20,40,60,80,100].map(level=>`<line x1="0" x2="1440" y1="${100-level}" y2="${100-level}"/>`).join('')
      +lines.map((line,i)=>line.length?`<polygon fill="url(#fade-${i})" points="0,101 ${line.map(([x,y])=>`${x},${100-y}`).join(' ')} 1440,101"/><polyline style="stroke:var(--_${CHANNELS[names[i]]||'channel'})" points="${line.map(([x,y])=>`${x},${100-y}`).join(' ')}"/>`:'').join(''));
    svg.setAttribute('preserveAspectRatio','none');
    if(this.previewTimer)element(plot,'div','now').style.left=this.previewMinute/1440*100+'%';
    const legend=element(box,'div','legend');for(const name of names){const el=element(legend,'span');colour(element(el,'i','swatch'),name);el.append(name);}
  }

  // --- Dialogs: native modal dialogs, so the focus stays inside and Escape cancels
  open(title,build,{save,submit='Save',left,image,onclose}={}){
    const opener=this.focusKey(),el=element(this.shadowRoot,'dialog'),form=element(el,'form'),fields=element(form,'fieldset');
    this.message='';this.failed=false;
    const heading=element(fields,'h3');heading.id='title-'+this.dialogs.length;heading.tabIndex=-1;if(image)icon(heading,image,32);heading.append(title);
    el.setAttribute('role','dialog');el.setAttribute('aria-modal','true');el.setAttribute('aria-labelledby',heading.id);
    const body=element(fields,'div','content'),message=element(form,'p','message');message.tabIndex=-1;
    const buttons=element(form,'fieldset','buttons');
    const dialog={el,fields:[fields,buttons],message,submit,close:()=>{
      if(!this.dialogs.includes(dialog))return;
      this.dialogs.splice(this.dialogs.indexOf(dialog),1);this.drop(el);el.close();el.remove();
      // The button that opened it was redrawn meanwhile.
      this.render();if(opener&&document.activeElement===document.body)this.focusOn(opener)||this.status.focus();
      onclose?.();
    },cancel:()=>{if(!this.busy){this.message='';this.failed=false;dialog.close();}},draw:()=>{body.replaceChildren();build(body,dialog);},redraw:()=>{
      if(!this.dialogs.includes(dialog))return;
      const key=this.focusKey();dialog.draw();this.render();
      if(document.activeElement===document.body)(key&&this.focusOn(key))||heading.focus();
    }};
    dialog.controls=[this.button(buttons,left?left.label:save?'Cancel':'Close',left?left.action:dialog.cancel,'secondary')];
    if(left)this.iconButton(form,'close','Close',dialog.cancel,'close');
    if(save){const el=element(buttons,'button','primary',submit);el.dataset.key=submit;dialog.controls.push(el);dialog.primary=el;}
    form.noValidate=true; // The dialog shows the browser's text itself, in the same place as other errors.
    form.onsubmit=async event=>{
      event.preventDefault();if(this.busy||!save)return;
      const wrong=form.querySelector('input:invalid');if(wrong){wrong.focus();return this.tell(wrong.validationMessage,true);}
      if(await save())dialog.close();
    };
    el.oncancel=event=>{event.preventDefault();dialog.cancel();};el.onclose=dialog.close;
    dialog.draw();this.dialogs.push(dialog);el.showModal();
    // The first field, or else the title, so that a screen reader starts at the top.
    (body.querySelector('input:not([type=radio]):enabled,[role=slider]')||heading).focus();
    this.render();return dialog;
  }
  confirm(title,text,className='text'){
    let sure=false;return new Promise(done=>this.open(title,body=>element(body,'p',className,text),{submit:'Confirm',save:()=>sure=true,onclose:()=>done(sure)}));
  }
  askPercent(value,done){
    let input,level;
    this.open('Percent',body=>{input=element(element(body,'label','field','0 to 100'),'input');Object.assign(input,{type:'number',min:0,max:100,step:1,required:true,value,inputMode:'numeric'});input.dataset.key='number';},
      {submit:'OK',save:()=>{level=Number(input.value);return true;},onclose:()=>level!==undefined&&done(level)});
  }
  editColours(bank,title){
    const levels=[...this.raw.auto[bank+'_levels']],baseline=this.raw.auto;
    this.open(title,body=>this.mixer(body,{size:250,levels}),{image:bank,save:()=>this.save('auto',{...baseline,[bank+'_levels']:levels},'',baseline)});
  }
  editRamp(name){
    const baseline=this.raw.auto,inputs=[];
    this.open(capital(name),body=>{
      ramp(baseline,name).forEach((minute,i)=>inputs.push(this.time(body,['Start time','End time'][i],minute)));
      element(body,'p','hint','The light’s local time. It can last up to four hours.');
    },{image:name,save:()=>{
      const [start,end]=inputs.map(input=>parse(input.value));
      return this.save('auto',{...baseline,[name]:{...clock(name==='sunrise'?start:end),ramp:(end-start+1440)%1440}},'',baseline);
    }});
  }
  editSleep(){
    const baseline=this.raw.auto;let on=Boolean(baseline.sleep),minute=on?minutes(baseline.sleep):1320,input;
    this.open('Sleep',(body,dialog)=>{
      const head=element(body,'div','head first');head.append('Switch the light off at night');
      this.toggle(head,'Switch the light off at night',on,checked=>{on=checked;if(input?.value)minute=parse(input.value);dialog.draw();this.focusOn('Switch the light off at night');});
      input=on?this.time(element(body,'div','content'),'Sleep time',minute):null;
    },{image:'sleep',save:()=>this.save('auto',{...baseline,sleep:on?clock(parse(input.value)):null},'',baseline)});
  }
  editPoint(index){
    const baseline=this.raw.professional,count=this.fixture.channels.length;
    let base=baseline[index],minute=base?.minute;
    if(!base){
      base=baseline.find(point=>point.minute===this.point)||baseline.at(-1);minute=(base.minute+60)%1440;
      while(baseline.some(point=>point.minute===minute))minute=(minute+1)%1440;
    }
    const levels=levelsOf(base,count);let input;
    this.open(index===undefined?'Add time point':'Time point '+(index+1),body=>{input=this.time(body,'Start time',minute);this.mixer(body,{size:250,levels});},{save:async()=>{
      const point={...base,minute:parse(input.value),...Object.fromEntries(levels.map((level,i)=>['channel_'+(i+1),level]))};
      const points=index===undefined?[...baseline,point]:baseline.with(index,point);
      const saved=await this.save('professional',points.sort((a,b)=>a.minute-b.minute),'',baseline);
      if(saved){this.point=point.minute;this.render();this.body.querySelector('.point.on')?.scrollIntoView({block:'nearest',inline:'nearest'});}
      return saved;
    }});
  }
  async deletePoint(minute){
    const baseline=this.raw.professional,[minimum]=this.fixture.professional_points;
    if(baseline.length<=minimum)return this.tell('A minimum of '+minimum+' time points is required.',true);
    if(await this.confirm('Delete time point',format(minute),'when'))await this.save('professional',baseline.filter(point=>point.minute!==minute),'',baseline);
  }
  listPoints(){
    const [minimum]=this.fixture.professional_points;
    this.open('Time points',(body,dialog)=>{
      const points=this.raw.professional;
      points.forEach((point,i)=>{
        const entry=element(body,'div','entry'),row=element(entry,'div','row');
        element(row,'span','number',String(i+1));element(row,'b','',format(point.minute));
        this.bin(row,'Delete time point '+format(point.minute),async()=>{await this.deletePoint(point.minute);dialog.redraw();}).disabled=points.length<=minimum;
        this.percents(entry,levelsOf(point,this.fixture.channels.length));
      });
      element(body,'p','hint','A minimum of '+minimum+' time points is required.');
    });
  }
  bin(parent,label,action){
    const el=this.button(parent,'',action,'bin',label);el.setAttribute('aria-label',label);el.title=label;icon(element(el,'i'),'bin',18);return el;
  }

  // --- Profiles: the app's factory schedules and the ones kept in Home Assistant
  profiles(){
    const kind=MODES[this.mode][2];
    return ['saved','factory'].flatMap(group=>Object.entries(this.library[group][kind]).map(([name,schedule])=>({name,schedule,saved:group==='saved'})));
  }
  currentProfile(){
    const matches=this.profiles().filter(({schedule})=>same(schedule,this.raw[MODES[this.mode][2]]));
    return matches.find(({name,saved})=>name===this.chosen?.name&&saved===this.chosen.saved)||matches[0];
  }
  exportProfile(){
    let chosen=this.currentProfile();const kind=MODES[this.mode][2];
    const dialog=this.open('Export profile',(body,{controls})=>{
      const profiles=this.profiles();chosen=profiles.find(({name,saved})=>name===chosen?.name&&saved===chosen.saved);
      const list=element(body,'div');list.setAttribute('role','radiogroup');list.setAttribute('aria-label','Profiles');
      const update=()=>{controls[0].disabled=!chosen?.saved;controls[1].disabled=!chosen;};
      for(const profile of profiles){
        const label=element(list,'label','profile');element(label,'span','',profile.name);if(profile.saved)element(label,'small','','saved');
        const input=element(label,'input');input.type='radio';input.name='profile';input.checked=profile===chosen;input.dataset.key='profile '+profile.name;input.onchange=()=>{chosen=profile;update();};
      }
      element(body,'p','hint',profiles.length?'Save stores the chosen profile on the light.':'No profile is available. Keep the current schedule with Save as.');update();
    },{save:()=>{
      const drop=kind==='auto'&&chosen.schedule.sleep&&!this.fixture.night_shutoff;this.chosen=chosen;
      return this.save(kind,drop?{...chosen.schedule,sleep:null}:chosen.schedule,drop?' This light has no night shutoff, so the night colours stay on until sunrise.':'');
    },left:{label:'Delete',action:async()=>{
      const {name}=chosen;
      if(await this.confirm('Notice','Delete the saved profile “'+name+'”? The light keeps its schedule.')){await this.store(name,null);dialog.redraw();}
    }}});
  }
  saveProfile(){
    const kind=MODES[this.mode][2],value=this.raw[kind],current=this.currentProfile();let input;
    this.open('Save profile as',body=>{input=element(element(body,'label','field','Profile name'),'input');Object.assign(input,{type:'text',required:true,pattern:'.*\\S.*',maxLength:60,value:current?.saved?current.name:''});},{save:async()=>{
      const name=input.value.trim();
      // Another browser may have saved this name since the card loaded.
      if(!await this.run(()=>this.request({type:'fluvalble/get_schedule',entry_id:this.entry},10000),data=>{this.library=data.library;}))return false;
      if(Object.hasOwn(this.library.saved[kind],name)&&!await this.confirm('Notice','Replace the saved profile “'+name+'”?'))return false;
      return this.store(name,value);
    }});
  }
  store(name,value){
    return this.run(()=>this._hass.callWS({type:'fluvalble/store_schedule',entry_id:this.entry,schedule:MODES[this.mode][2],name,value}),({library})=>{
      this.library=library;this.chosen={name,saved:true};return '“'+name+'” is '+(value?'saved in':'deleted from')+' Home Assistant.';
    });
  }

  // --- Timed effects
  async dynamic(){
    if(!this.raw.effects)await this.load(true);
    if(this.failed)return;
    if(!this.raw.effects)return this.tell('The light has not reported its timed effects. Press Reload to read it.',true);
    if(this.fixture.effect_windows===1)this.editEffect(0);else this.listEffects();
  }
  listEffects(){
    const limit=this.fixture.effect_windows;
    this.open('Weather effect',(body,dialog)=>{
      const items=this.raw.effects,change=async value=>{await this.save('effects',value,'',items);dialog.redraw();};
      if(!items.length)element(body,'p','text','No timed effect is stored on the light.');
      items.forEach((item,i)=>{
        const name='Timed effect '+(i+1),row=element(element(body,'div','entry'),'div','row');
        const edit=this.button(row,'',()=>this.editEffect(i,dialog),'window',name);
        edit.setAttribute('aria-label',`${name}: ${item.effect}, ${item.start} to ${item.end}, ${item.weekdays.map(capital).join(', ')||'no weekday'}`);
        weather(element(edit,'span'),item.effect);edit.append(item.start+'-'+item.end);
        const week=element(edit,'div','week');for(const day of DAYS)element(week,'i',item.weekdays.includes(day)?'on':'',day[0].toUpperCase());
        const side=element(row,'div');
        this.bin(side,'Delete '+name,async()=>{if(await this.confirm('Notice','Please confirm the deletion of '+name.toLowerCase()+'.'))await change(items.filter(other=>other!==item));});
        this.toggle(side,name+' on',item.enabled,enabled=>change(items.with(i,{...item,enabled})));
      });
      if(items.length<limit)this.iconButton(body,'plus','Add timed effect',()=>this.editEffect(items.length,dialog),'add',24);
      element(body,'p','hint','The light stores up to '+limit+' timed effects, with each weekday in one of them only.').style.marginTop='12px';
    });
  }
  editEffect(index,list){
    const baseline=this.raw.effects,stored=baseline[index];
    const item=structuredClone(stored||{start:'20:00',end:'20:30',effect:this.fixture.effect_options[0],weekdays:[],enabled:true}),others=baseline.filter((_,i)=>i!==index);
    let start,end;
    this.open('Weather effect',body=>{
      const head=element(body,'div','head first');head.append('Effect on');const power=this.toggle(head,'Effect on',item.enabled,on=>{item.enabled=on;power.setAttribute('aria-checked',String(on));});
      const frame=element(body,'div','frame'),tiles=this.effectTiles(frame,[...new Set([...this.fixture.effect_options,item.effect])],item.effect,name=>{item.effect=text.textContent=name;tiles.forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.key===name)));});
      const text=element(frame,'p','hint',item.effect);
      element(body,'div','head','Repeat');const days=element(body,'div','days');
      for(const day of DAYS){
        const el=this.button(days,capital(day.slice(0,3)),()=>{const on=!item.weekdays.includes(day);item.weekdays=DAYS.filter(d=>d===day?on:item.weekdays.includes(d));el.setAttribute('aria-pressed',String(on));},'',capital(day));
        const on=item.weekdays.includes(day);el.setAttribute('aria-label',capital(day));el.setAttribute('aria-pressed',String(on));
        if(!on&&others.some(other=>other.weekdays.includes(day))){el.disabled=true;el.title='Used by another timed effect';}
      }
      element(body,'div','head','Time setting');const span=element(body,'div','span');
      start=this.time(span,'Start',parse(item.start),'');element(span,'i');end=this.time(span,'End',parse(item.end),'');
    },{save:async()=>{
      const next={...item,start:start.value.slice(0,5),end:end.value.slice(0,5)};
      const saved=await this.save('effects',stored?baseline.with(index,next):[...baseline,next],'',baseline);
      if(saved)list?.redraw();return saved;
    }});
  }

  // --- Preview: the light runs through its stored day in about 43 seconds
  preview(){
    if(this.previewTimer)return this.run(()=>this._hass.callService('fluvalble','stop_preview',{entry_id:this.entry},undefined,false),()=>{this.endPreview();return 'Preview stopped.';});
    return this.run(()=>this._hass.callService('fluvalble','preview_native_schedule',{entry_id:this.entry,mode:this.mode},undefined,false),()=>{
      const started=performance.now();this.previewMinute=0;
      // The answer can come after the card left the page.
      if(this.isConnected)this.previewTimer=setInterval(()=>{
        this.previewMinute=Math.floor((performance.now()-started)*.0333);
        if(this.previewMinute>=1440){this.endPreview();this.tell('Preview finished.');return;}
        const line=this.body.querySelector('.now');if(line)line.style.left=this.previewMinute/1440*100+'%';
      },matchMedia('(prefers-reduced-motion:reduce)').matches?2000:100);
      return 'The light now runs through its stored day in about 43 seconds.';
    });
  }
  endPreview(){clearInterval(this.previewTimer);this.previewTimer=null;}

  // --- Screens
  render(){
    const active=this.shadowRoot.activeElement,focused=this.page.contains(active)&&active.dataset.key,scrolled=this.body.querySelector('.points')?.scrollLeft;
    clearTimeout(this.holdTimer);
    const device=this._hass?.devices?.[this.entities.device_id];
    this.heading.textContent=this.heading.title=this.config?.title||device?.name_by_user||device?.name||'Fluval light';
    this.page.classList.toggle('busy',Boolean(this.busy));this.page.setAttribute('aria-busy',String(Boolean(this.busy)));
    this.reload.disabled=Boolean(this.busy)||!this.entry;
    this.status.textContent=this.busy||this.message;this.status.setAttribute('role',this.failed?'alert':'status');this.status.classList.toggle('failed',this.failed);
    const ready=this.entry&&this.fixture?.channels.length,locked=Boolean(this.busy||this.previewTimer);
    this.tabs.replaceChildren();
    for(const [mode,[text,name]] of Object.entries(MODES)){
      const tab=this.button(this.tabs,text,()=>this.setMode(mode),'',name);tab.setAttribute('aria-label',name);tab.setAttribute('aria-pressed',String(Boolean(ready)&&this.mode===mode));tab.disabled=locked||!ready;
    }
    this.drop(this.body);this.body.replaceChildren();
    const kind=MODES[this.mode][2];
    if(!this.entry)this.empty('Choose a Fluval light in this card’s visual configuration to get started.');
    else if(!ready)this.empty(this.busy?'Loading…':'Home Assistant has not found this light yet. Check that it is powered and in reach, then press Reload.');
    else if(!kind)this.renderManual();
    else if(!this.raw[kind])this.empty('No saved '+MODES[this.mode][1]+' schedule is available in Home Assistant. Press Reload to read it from the light.');
    else{
      if(this._hass?.user?.is_admin===false)element(this.body,'p','name hint','Only an administrator of Home Assistant can change a schedule or a saved profile.');
      const profile=this.currentProfile();if(profile)element(this.body,'p','name',profile.name);
      if(kind==='auto')this.renderAuto();else this.renderProfessional();
      this.renderBar();
    }
    if(locked)for(const el of this.body.querySelectorAll('button'))if(el.dataset.key!=='preview'||this.busy)el.disabled=true;
    const points=this.body.querySelector('.points');if(points&&scrolled)points.scrollLeft=scrolled;
    if(focused&&!this.page.contains(this.shadowRoot.activeElement))[...this.page.querySelectorAll('[data-key]')].find(el=>el.dataset.key===focused)?.focus();
    for(const {el,fields,message,primary,submit} of this.dialogs){
      for(const part of fields)part.disabled=Boolean(this.busy);
      el.setAttribute('aria-busy',String(Boolean(this.busy)));
      if(primary)primary.textContent=this.busy||submit;
      message.textContent=el===this.surface?this.message:'';message.className='message'+(this.failed?' failed':'');message.setAttribute('role',this.failed?'alert':'status');
    }
  }
  empty(text){element(this.body,'p','empty',text);}
  renderManual(){
    const {light,presets}=this.entities,state=this.state(light),levels=[...this.levels()];
    const dial=this.mixer(this.body,{size:295,height:284,levels,channel:this.channel,allowed:()=>(same(levels,this.mix.sent)&&!levels.some(Boolean))||this.isOn(),mix:this.mix,onselect:channel=>{this.channel=channel;},onchange:()=>this.setLevels(levels)});
    const on=state?.state==='on',power=this.iconButton(dial,'power','Light',()=>this.run(()=>this.call('light',on?'turn_off':'turn_on',{entity_id:light})),'power',30);
    power.setAttribute('aria-pressed',String(on));power.title=on?'Turn the light off':'Turn the light on';power.disabled=!state||state.state==='unavailable';
    if(presets.some(Boolean)){
      const row=element(this.body,'div','presets');row.setAttribute('role','group');row.setAttribute('aria-label','Presets');
      for(const slot of [1,2,3,4]){
        const el=this.button(row,'P'+slot,()=>this.recallPreset(slot));el.title='Press to load, hold to save the current light';
        el.setAttribute('aria-pressed',String(this.preset?.slot===slot&&same(this.preset.levels,levels)));this.hold(el,()=>this.savePreset(slot));
      }
      this.button(this.body,'Save to P1–P4…',()=>this.choosePreset(),'link');
    }
    const options=(state?.attributes?.effect_list||[]).filter(name=>this.fixture.effect_options.includes(name));
    if(options.length){
      const running=state.attributes.effect;
      // Pressing the running effect ends it.
      this.effectTiles(element(this.body,'div','weather'),options,running,name=>{
        if(!this.isOn())return;
        this.preset=null;this.run(()=>this.call('light','turn_on',{entity_id:light,effect:name===running?'off':name}));
      });
    }
  }
  choosePreset(){
    this.open('Save preset',(body,dialog)=>{
      element(body,'p','hint','Choose where to keep the current light. It replaces what is stored there.');
      const choices=element(body,'div','choices');
      for(const slot of [1,2,3,4])this.button(choices,'P'+slot,async()=>{if(await this.savePreset(slot))dialog.close();},'secondary','Save to P'+slot).setAttribute('aria-label','Save to P'+slot);
    });
  }
  tile(parent,image,title,action){
    const el=this.button(parent,'',action,'tile',title),head=element(el,'b');icon(element(head,'span','disc'),image,18);head.append(title);return el;
  }
  renderAuto(){
    const auto=this.raw.auto,times=name=>ramp(auto,name).map(format).join('-');
    this.chart(autoLines(auto),'Automatic schedule: sunrise '+times('sunrise')+', sunset '+times('sunset')+(auto.sleep?', off at '+format(minutes(auto.sleep)):''));
    const box=element(this.body,'div','settings'),pair=element(box,'div','pair'),trio=element(box,'div','trio');
    for(const [bank,title] of [['day','Day light'],['night','Night light']]){
      const el=this.tile(pair,bank,title,()=>this.editColours(bank,title));el.setAttribute('aria-label',title+': '+this.percents(el,auto[bank+'_levels']));
    }
    for(const name of ['sunrise','sunset'])element(this.tile(trio,name,capital(name),()=>this.editRamp(name)),'span','',times(name));
    // Some first-generation lights store no night shutoff.
    if(this.fixture.night_shutoff)element(this.tile(trio,'sleep','Sleep',()=>this.editSleep()),'span','',auto.sleep?format(minutes(auto.sleep)):'Disabled');
  }
  renderProfessional(){
    const points=this.raw.professional,[,maximum]=this.fixture.professional_points,count=this.fixture.channels.length;
    this.chart(this.fixture.channels.map((_,i)=>dayLine(points.map(point=>[point.minute,point['channel_'+(i+1)]]))),'Professional schedule with time points at '+points.map(point=>format(point.minute)).join(', '));
    const box=element(this.body,'div','list');element(box,'p','count',points.length+' of '+maximum+' time points set');
    const row=element(box,'div','row'),scroll=way=>strip.scrollBy({left:way*180,behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});
    this.iconButton(row,'left','Earlier time points',()=>scroll(-1),'arrow',25);
    const strip=element(row,'div','points');strip.setAttribute('role','group');strip.setAttribute('aria-label','Time points');
    points.forEach((point,i)=>{
      const el=this.button(strip,'',()=>{this.point=point.minute;this.editPoint(i);},'point'+(point.minute===this.point?' on':''),'point '+(i+1)),time=element(el,'b');
      icon(time,'clock',13);time.append(format(point.minute));
      const names=this.fixture.channels.map((name,n)=>{
        const level=point['channel_'+(n+1)],line=element(el,'span');line.title=name;colour(element(line,'i','swatch'),name);line.append(level+'%');return name+' '+level+'%';
      });
      element(el,'em','',String(i+1).padStart(2,'0'));el.setAttribute('aria-label','Time point '+(i+1)+', '+format(point.minute)+': '+names.join(', '));
      this.hold(el,()=>this.deletePoint(point.minute));
    });
    this.iconButton(row,'right','Later time points',()=>scroll(1),'arrow',25);
    const footer=element(box,'div','footer');this.iconButton(footer,'edit','Edit time points',()=>this.listPoints(),'big',24);
    const add=this.iconButton(footer,'plus','Add time point',()=>this.editPoint(),'big',24);if(points.length>=maximum){add.disabled=true;add.title='The light stores up to '+maximum+' time points';}
  }
  renderBar(){
    const bar=element(this.body,'div','bar'),item=(image,text,action,key=text)=>{const el=this.button(bar,'',action,'',key);if(image)icon(element(el,'span','disc'),image,21);el.append(text);return el;};
    item('export','Export',()=>this.exportProfile());item('save','Save as',()=>this.saveProfile());
    item(...(this.previewTimer?['stop','Stop']:['play','Preview']),()=>this.preview(),'preview').classList.toggle('active',Boolean(this.previewTimer));
    if(!this.fixture.effect_windows)return;
    const next=this.raw.effects?.find(effect=>effect.enabled),el=item(next?'':'dynamic',next?'':'Dynamic',()=>this.dynamic(),'Dynamic');
    if(!next)return;
    weather(el,next.effect).style.width='24px';element(el,'span','',next.start+'-'+next.end);
    const chips=element(el,'span','chips');for(const day of next.weekdays.slice(0,2))element(chips,'i','',capital(day.slice(0,3)));
    el.setAttribute('aria-label','Dynamic: '+next.effect+', '+next.start+' to '+next.end+', '+next.weekdays.map(capital).join(', '));
  }
}
class FluvalScheduleColoursEditor extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'});}
  setConfig(config){this.config=config;this.render();}
  set hass(value){this._hass=value;if(!this.started){this.started=true;FluvalScheduleColours.prototype.request.call(this,{type:'fluvalble/colour_editor_devices'},10000).then(devices=>{this.devices=devices;this.render();}).catch(error=>{this.error=error.message;this.render();});}}
  render(){
    // The editor belongs to Home Assistant's own dialog, so it keeps the theme's colours.
    this.shadowRoot.innerHTML='<style>select{width:100%;padding:12px;margin-top:6px;font:inherit;background:var(--card-background-color,#fff);color:inherit;border:1px solid var(--divider-color,#ddd);border-radius:8px}</style>';
    if(!this.devices){this.shadowRoot.append(document.createTextNode(this.error||'Loading Fluval lights…'));if(this.error){const retry=document.createElement('button');retry.textContent='Retry';retry.onclick=()=>{this.started=false;this.error='';this.hass=this._hass;};this.shadowRoot.append(retry);}return;}
    const label=document.createElement('label');label.textContent='Fluval light';const select=document.createElement('select');select.setAttribute('aria-label','Fluval light');
    select.add(new Option('Select a light',''));this.devices.forEach(d=>select.add(new Option(d.name,d.id)));select.value=this.config?.entry_id||'';
    select.onchange=()=>{this.config={...this.config,entry_id:select.value};this.dispatchEvent(new CustomEvent('config-changed',{detail:{config:this.config},bubbles:true,composed:true}));};
    label.append(select);this.shadowRoot.append(label);
  }
}
for(const [name,component] of [['fluval-schedule-colours-editor',FluvalScheduleColoursEditor],['fluval-schedule-colours',FluvalScheduleColours]])if(!customElements.get(name))customElements.define(name,component);
window.customCards=window.customCards||[];
if(!window.customCards.some(x=>x.type==='fluval-schedule-colours'))window.customCards.push({type:'fluval-schedule-colours',name:'Fluval light',description:'Control a Fluval light and edit the schedules it stores, laid out like the FluvalConnect app.',preview:false});
// The popup of a Fluval light shows this card instead of the standard light popup.
// shortcut: 'hass-more-info' is not a documented frontend API; if Home Assistant changes it, the standard popup opens as before.
if(!window.fluvalLightPopup){window.fluvalLightPopup=true;let asking;window.addEventListener('hass-more-info',async event=>{
  const detail=event.detail||{},id=detail.entityId,view=detail.view||detail.tab,home=()=>document.querySelector('home-assistant'),hass=home()?.hass,entity=hass?.entities?.[id];
  const entries=hass?.devices?.[entity?.device_id]?.config_entries||[];
  // A request for another view of the standard popup, its history or settings for example, is left alone.
  if(detail.fluvalStandard||(view&&view!=='info')||entity?.platform!=='fluvalble'||!id.startsWith('light.')||!entries.length)return;
  event.stopImmediatePropagation();
  const standard=()=>home().dispatchEvent(new CustomEvent('hass-more-info',{detail:{...detail,fluvalStandard:true},bubbles:true,composed:true}));
  // The device can belong to a second integration as well, one that tracks Bluetooth devices for example. A second tap while that is looked up opens nothing more.
  if(asking)return;
  let entry=entries[0];
  if(entries.length>1)try{asking=true;entry=(await FluvalScheduleColours.prototype.request.call({_hass:hass},{type:'fluvalble/colour_editor_devices'},10000)).map(light=>light.id).find(found=>entries.includes(found));}catch{entry=undefined;}finally{asking=false;}
  if(!entry)return standard();
  const dialog=document.createElement('dialog'),card=document.createElement('fluval-schedule-colours'),bar=document.createElement('div');
  dialog.setAttribute('aria-label','Fluval light');dialog.style.cssText='padding:0;border:0;border-radius:12px;background:#080c1f;width:min(460px,100vw);max-width:100vw;max-height:100dvh;overflow:auto';
  bar.style.cssText='display:flex;justify-content:space-between;padding:0 12px 12px';
  const button=(text,action)=>{const el=document.createElement('button');el.type='button';el.textContent=text;el.style.cssText='min-height:40px;padding:0 16px;border:1px solid #33416e;border-radius:24px;background:#101525;color:#fff;font:inherit;cursor:pointer';el.onclick=action;bar.append(el);};
  button('Standard view',()=>{dialog.close();standard();});
  button('Close',()=>dialog.close());
  card.setConfig({type:'custom:fluval-schedule-colours',entry_id:entry});card.hass=hass;
  // shortcut: nothing tells a popup outside a dashboard that the states changed, so it looks ten times a second while open.
  const timer=setInterval(()=>{const now=home()?.hass;if(now&&now!==card._hass)card.hass=now;},100);
  dialog.addEventListener('close',()=>{clearInterval(timer);dialog.remove();});
  dialog.addEventListener('click',click=>{if(click.target===dialog)dialog.close();});
  dialog.append(card,bar);document.body.append(dialog);dialog.showModal();
},true);}
}

function waitForHomeAssistant(attempt=0) {
  if(customElements.get('home-assistant')) {
    registerFluvalScheduleCard();
    return;
  }
  if(attempt>=600) {
    console.error('Fluval schedule card: Home Assistant frontend did not become ready; reload the page to retry.');
    return;
  }
  setTimeout(()=>waitForHomeAssistant(attempt+1),100);
}
waitForHomeAssistant();
