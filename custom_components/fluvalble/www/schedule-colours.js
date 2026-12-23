// HA installs its scoped-element registry before defining its application shell.
// Defining against the earlier native registry leaves picker metadata pointing
// to an element that the final registry cannot resolve.
function registerFluvalScheduleCard() {
const css = `
:host{display:block;color:var(--primary-text-color,#202124);font-family:var(--paper-font-body1_-_font-family,Roboto,Arial,sans-serif)}
*{box-sizing:border-box}ha-card{display:block;background:var(--ha-card-background,var(--card-background-color,#fff));border:1px solid var(--divider-color,#ddd);border-radius:var(--ha-card-border-radius,16px);overflow:hidden}
header{padding:22px 24px 16px}h2{font-size:20px;font-weight:500;margin:0 0 5px}.subtitle,.muted{color:var(--secondary-text-color,#667085);font-size:13px}.tabs{display:flex;border-bottom:1px solid var(--divider-color,#ddd);padding:0 20px;gap:24px}
button{font:inherit;cursor:pointer;border:0;background:none;color:inherit}button:disabled{opacity:.45;cursor:default}.tab{padding:13px 2px;font-size:14px;border-bottom:3px solid transparent}.tab.active{color:var(--primary-color,#03a9f4);border-color:var(--primary-color,#03a9f4)}
.body{padding:20px 24px}.bank{border:1px solid var(--divider-color,#ddd);border-radius:12px;margin-bottom:14px;overflow:hidden}.bank summary{cursor:pointer;list-style:none;padding:16px;display:flex;align-items:center;gap:12px}.bank summary::after{content:'⌄';margin-left:auto;color:var(--secondary-text-color)}.bank[open] summary::after{content:'⌃'}.bank-title{font-size:15px;font-weight:500}.bank-icon{width:34px;height:34px;border-radius:50%;display:grid;place-items:center;background:var(--secondary-background-color,#f4f6f8);font-size:20px}.channels{padding:0 16px 10px}.channel{padding:10px 0}.row{display:flex;align-items:center;justify-content:space-between;font-size:14px;margin-bottom:10px}.value{font-variant-numeric:tabular-nums;color:var(--secondary-text-color)}input[type=range]{appearance:none;width:100%;height:6px;border-radius:4px;outline:none;background:linear-gradient(to right,var(--primary-color,#03a9f4) var(--fill),var(--divider-color,#ddd) var(--fill));cursor:pointer}input[type=range]::-webkit-slider-thumb{appearance:none;width:18px;height:18px;background:var(--primary-color,#03a9f4);border:3px solid var(--card-background-color,#fff);border-radius:50%;box-shadow:0 0 0 1px var(--primary-color,#03a9f4)}
.points{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 20px}.point{padding:10px 14px;border:1px solid var(--divider-color,#ddd);border-radius:10px;font-size:14px;font-variant-numeric:tabular-nums}.point.active{border-color:var(--primary-color,#03a9f4);color:var(--primary-color,#03a9f4);background:color-mix(in srgb,var(--primary-color,#03a9f4) 10%,transparent)}
.section-title{font-size:15px;font-weight:500;margin:0 0 16px}.note{font-size:13px;color:var(--secondary-text-color);line-height:1.5;margin:4px 0}.empty{padding:24px 0;line-height:1.6}.footer{border-top:1px solid var(--divider-color,#ddd);padding:16px 24px;display:flex;align-items:center;gap:10px}.status{font-size:12px;color:var(--secondary-text-color);flex:1}.status.dirty{color:var(--primary-color,#03a9f4)}.action{font-size:14px;font-weight:500;border-radius:20px;padding:10px 16px;color:var(--primary-color,#03a9f4)}.primary{background:var(--primary-color,#03a9f4);color:var(--text-primary-color,#fff)}.message{font-size:13px;line-height:1.5;margin:0 0 16px;padding:12px;border-radius:8px;background:var(--secondary-background-color,#f4f6f8)}select{width:100%;padding:12px;font:inherit;background:var(--card-background-color,#fff);color:inherit;border:1px solid var(--divider-color,#ddd);border-radius:8px}
input[type=time]{font:inherit;color:inherit;background:var(--secondary-background-color,#f4f6f8);border:1px solid var(--divider-color,#ddd);border-radius:8px;padding:8px;margin-left:12px;max-width:150px}.row>label:has(input,select){display:flex;align-items:center;justify-content:space-between;width:100%}.row select{width:auto;max-width:65%;margin-left:12px;padding:8px}input[type=checkbox]{width:20px;height:20px;margin-left:12px;accent-color:var(--primary-color,#03a9f4)}
.bank.channels{padding-top:12px}.days{display:flex;flex-wrap:wrap;gap:4px 14px}.days input{margin-left:6px}.actions{display:flex;flex-wrap:wrap;gap:4px;margin:0 0 14px}
@media(max-width:380px){header,.body{padding:16px}.footer{padding:12px;gap:0}.action{padding:10px}.status{max-width:110px}}
`;
const DAYS=['sunday','monday','tuesday','wednesday','thursday','friday','saturday'];
// Per tab: its name, what to call an empty one, and the modes it can be saved in.
const TABS={
  auto:['Automatic','Automatic schedule',['automatic']],
  professional:['Professional','Professional schedule',['professional']],
  effects:['Timed effects','timed effects',['automatic','professional']],
};
const canonical=value=>JSON.stringify(value,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?Object.fromEntries(Object.entries(v).sort()):v);
const same=(a,b)=>canonical(a)===canonical(b);
const clock=minute=>({hour:Math.floor(minute/60),minute:minute%60});
const minutes=value=>value.hour*60+value.minute;
const format=minute=>String(Math.floor(minute/60)).padStart(2,'0')+':'+String(minute%60).padStart(2,'0');
const parse=value=>{const [h,m]=value.split(':').map(Number);return h*60+m;};
const element=(parent,tag,className='',text='')=>{const el=document.createElement(tag);el.className=className;el.textContent=text;parent.append(el);return el;};
class FluvalScheduleColours extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'});this.mode='auto';this.loadGeneration=0;this.reset();}
  // raw is what the light reported, draft is what the card shows; both hold auto, professional and effects.
  reset(){this.busy=false;this.message='';this.fixture=null;this.library=null;this.raw={};this.draft={};this.selected=0;this.bankOpen={};}
  setConfig(config){const changed=this.entry!==config.entry_id;this.config=config;this.entry=config.entry_id;if(changed){this.started=false;this.loadGeneration++;this.reset();}this.render();if(changed&&this._hass&&this.entry){this.started=true;this.load(false);}}
  set hass(value){this._hass=value;if(!this.started&&this.entry){this.started=true;this.load(false);}}
  static getConfigElement(){return document.createElement('fluval-schedule-colours-editor');}
  static getStubConfig(){return {type:'custom:fluval-schedule-colours'};}
  getCardSize(){return 7;}
  isDirty(mode=this.mode){return !same(this.raw[mode],this.draft[mode]);}
  async run(request,apply){
    const generation=this.loadGeneration,focused=this.focusKey();let message;
    this.busy=true;this.message='';this.render();
    try{
      const result=await request();
      if(generation!==this.loadGeneration)return;
      message=apply(result);
    }catch(error){if(generation!==this.loadGeneration)return;message=error.message||String(error);}
    this.busy=false;this.message=message||'';this.render();
    // The button was disabled meanwhile, which drops the focus; the message takes it when the button stays disabled.
    if(focused&&document.activeElement===document.body)this.focusOn(focused)||this.shadowRoot.querySelector('.message')?.focus();
  }
  focusKey(){return this.shadowRoot.activeElement?.dataset.key;}
  focusOn(key){[...this.shadowRoot.querySelectorAll('[data-key]')].find(el=>el.dataset.key===key)?.focus();return this.focusKey();}
  async load(discard=true,refresh=false){
    if(discard&&Object.keys(TABS).some(mode=>this.isDirty(mode))&&!window.confirm('Discard unsaved changes and reload from the light?'))return;
    this.loadGeneration++;
    await this.run(()=>this.request({type:'fluvalble/get_schedule',entry_id:this.entry,refresh,schedule:this.mode},refresh?35000:10000),data=>{
      if(refresh&&!data.refresh_ok)throw Error('Could not read the light. Check its connection and try Reload.');
      this.fixture=data.fixture;this.library=data.library;this.raw=data.colour_editor;this.draft=structuredClone(this.raw);this.selected=0;
      if(!this.fixture.effect_windows&&this.mode==='effects')this.mode='auto';
    });
  }
  request(message,timeout){
    let timer;return Promise.race([this._hass.callWS(message),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('The fixture request timed out. Try Reload when the light is available.')),timeout);})]).finally(()=>clearTimeout(timer));
  }
  // A cleared time is not in the draft, so it must be filled in before the draft is used.
  timesComplete(){
    return ![...this.shadowRoot.querySelectorAll('input[type=time]')].some(input=>{
      const bank=input.checkValidity()?null:input.closest('details');if(bank)bank.open=true;
      return !input.reportValidity();
    });
  }
  async save(){
    if(!this.timesComplete())return;
    const mode=this.mode,point=this.draft.professional?.[this.selected];
    await this.run(()=>this._hass.callWS({type:'fluvalble/save_schedule',entry_id:this.entry,schedule:mode,value:this.draft[mode],baseline:this.raw[mode]}),({schedule})=>{
      this.raw[mode]=schedule;this.draft[mode]=structuredClone(schedule);
      if(mode==='professional')this.selected=Math.max(0,schedule.findIndex(({minute})=>minute===point.minute));
      return 'Changes saved to the light.';
    });
  }
  store(name,value){
    return this.run(()=>this._hass.callWS({type:'fluvalble/store_schedule',entry_id:this.entry,schedule:this.mode,name,value}),({library})=>{
      this.library=library;this.chosen=name;return '“'+name+'” is '+(value?'saved in':'deleted from')+' Home Assistant.';
    });
  }
  action(service,message,data={}){
    return this.run(()=>this._hass.callService('fluvalble',service,{entry_id:this.entry,...data},undefined,false),()=>message);
  }
  button(parent,text,handler,disabled=false,className='action'){
    const el=element(parent,'button',className,text);el.type='button';el.disabled=this.busy||disabled;el.dataset.key=text;el.onclick=handler;return el;
  }
  input(parent,type,labelText,key=labelText){
    const label=element(element(parent,'div','row'),'label','',labelText);
    const input=element(label,type==='select'?'select':'input');if(type!=='select')input.type=type;
    input.disabled=this.busy;input.setAttribute('aria-label',key);input.dataset.key=key;return input;
  }
  time(parent,labelText,minute,onchange,key){
    const input=this.input(parent,'time',labelText,key);input.step=60;input.value=format(minute);input.required=true;
    input.onchange=()=>{if(input.value&&input.checkValidity()){onchange(parse(input.value));this.updateFooter();}};
  }
  toggle(parent,labelText,checked,onchange,key,disabled=false){
    const input=this.input(parent,'checkbox',labelText,key);input.checked=checked;input.disabled=this.busy||disabled;
    input.onchange=()=>{onchange(input.checked);this.render();};
  }
  channels(parent,id,get,set){
    const panel=element(parent,'div','channels');
    this.fixture.channels.forEach((name,i)=>{
      const field=element(panel,'div','channel');const row=element(field,'div','row');
      const label=element(row,'label','',name);label.htmlFor='channel-'+id+'-'+i;
      const value=element(row,'span','value',get(i)+'%');
      const input=element(field,'input');input.type='range';input.id=label.htmlFor;input.dataset.key=input.id;input.min=0;input.max=100;input.step=1;input.value=get(i);input.disabled=this.busy;input.style.setProperty('--fill',input.value+'%');
      input.oninput=()=>{set(i,Number(input.value));value.textContent=input.value+'%';input.style.setProperty('--fill',input.value+'%');this.updateFooter();};
    });
  }
  render(){
    // Capture native details state before replacing the DOM, including a toggle
    // whose asynchronous toggle event has not fired yet.
    if(this.renderedEntry===this.entry)for(const bank of this.shadowRoot.querySelectorAll('details[data-bank]'))this.bankOpen[bank.dataset.bank]=bank.open;
    this.renderedEntry=this.entry;
    const focused=this.focusKey();
    this.shadowRoot.innerHTML='<style>'+css+'</style><ha-card><header><h2></h2><div class="subtitle">Schedules stored on the light</div></header><nav class="tabs" aria-label="Schedule"></nav><div class="body"></div><footer class="footer"></footer></ha-card>';
    this.shadowRoot.querySelector('h2').textContent=this.config?.title||this.fixture?.name||'Fluval schedule';
    const body=this.shadowRoot.querySelector('.body'),tabs=this.shadowRoot.querySelector('.tabs');
    for(const [mode,[label]] of Object.entries(TABS)){
      if(mode==='effects'&&!this.fixture?.effect_windows)continue;
      const tab=this.button(tabs,label,()=>{this.mode=mode;this.message='';this.render();},false,'tab'+(this.mode===mode?' active':''));
      tab.setAttribute('aria-pressed',String(this.mode===mode));
    }
    if(this.message){const el=element(body,'div','message',this.message);el.setAttribute('role','status');el.tabIndex=-1;}
    const [,title,modes]=TABS[this.mode];
    if(this.fixture?.mode&&!modes.includes(this.fixture.mode))element(body,'p','note','The light is currently in '+this.fixture.mode+' mode. These tabs only select what to view; they do not change the light’s mode. Select '+modes.join(' or ')+' on the device mode control before saving here.');
    if(!this.entry)element(body,'div','empty muted','Choose a Fluval light in this card’s visual configuration to get started.');
    else if(!this.draft[this.mode])element(body,'div','empty muted',this.busy?'Loading saved schedule…':'No saved '+title+' is available in Home Assistant. Select '+modes.join(' or ')+' mode on the light, then Reload to read it.');
    else{
      if(this.mode==='effects')this.renderEffects(body);
      else{
        this.renderLibrary(body);
        if(this.mode==='auto')this.renderAuto(body);else this.renderProfessional(body);
        const preview=element(body,'div','actions');
        this.button(preview,'Preview on light',()=>this.action('preview_native_schedule','The light now runs through its stored day in about 43 seconds. Unsaved changes are not shown.',{mode:modes[0]}));
        this.button(preview,'Stop preview',()=>this.action('stop_preview','Preview stopped.'));
      }
      element(body,'p','note','Changes stay here until saved. Times use the light’s local clock.'+(this.mode==='auto'?' Sunrise and sunset can last up to four hours.':''));
    }
    this.updateFooter();
    if(focused)this.focusOn(focused);
  }
  renderLibrary(body){
    const kind=this.mode,draft=this.draft[kind];let loaded='',saved=false;
    const select=this.input(body,'select','Load a schedule');select.add(new Option('Choose…',''));
    for(const [group,label] of [['saved','Saved'],['factory','Built-in presets']]){
      const entries=Object.entries(this.library[group][kind]);if(!entries.length)continue;
      const options=element(select,'optgroup');options.label=label;
      for(const [name,schedule] of entries){
        const match=same(draft,schedule)&&(!loaded||name===this.chosen&&name!==loaded);if(match){loaded=name;saved=group==='saved';}
        const option=new Option(name,name,match,match);option.schedule=schedule;options.append(option);
      }
    }
    select.onchange=()=>{
      const {schedule,text}=select.selectedOptions[0];
      if(schedule&&(!this.isDirty()||window.confirm('Discard unsaved changes and load “'+text+'”?'))){
        this.draft[kind]=structuredClone(schedule);this.selected=0;this.chosen=text;
        this.message='“'+text+'” is loaded here. Press Save changes to store it on the light.';
        if(kind==='auto'&&schedule.sleep&&!this.fixture.night_shutoff){
          this.draft.auto.sleep=null;
          this.message+=' This light has no night shutoff, so the night colours stay on until sunrise.';
        }
      }
      this.render();
    };
    const actions=element(body,'div','actions');
    this.button(actions,'Save as…',async()=>{
      if(!this.timesComplete())return;
      const name=window.prompt('Name for this schedule',saved?loaded:'')?.trim();if(!name)return;
      const generation=this.loadGeneration;
      // Another browser may have saved this name since the card loaded.
      await this.run(()=>this.request({type:'fluvalble/get_schedule',entry_id:this.entry},10000),data=>{this.library=data.library;});
      // The card may show another light by now.
      if(generation===this.loadGeneration&&!this.message&&(!Object.hasOwn(this.library.saved[kind],name)||window.confirm('Replace the saved schedule “'+name+'”?')))this.store(name,draft);
    });
    this.button(actions,'Delete saved',()=>{if(window.confirm('Delete the saved schedule “'+loaded+'”? The light keeps its schedule.'))this.store(loaded,null);},!saved);
  }
  renderAuto(body){
    const draft=this.draft.auto;
    for(const [target,title,icon,name] of [['day','Day','☀','sunrise'],['night','Night','☾','sunset']]){
      const bank=element(body,'details','bank');bank.dataset.bank=target;bank.open=this.bankOpen[target]??false;
      bank.ontoggle=()=>{if(bank.isConnected)this.bankOpen[target]=bank.open;};
      const summary=element(bank,'summary');element(summary,'span','bank-icon',icon);element(summary,'span','bank-title',title);
      const timing=element(bank,'div','channels');
      // Sunrise is stored by its start, sunset by its end.
      const range=()=>{const at=minutes(draft[name]),ramp=draft[name].ramp;return target==='day'?[at,(at+ramp)%1440]:[(at-ramp+1440)%1440,at];};
      ['starts','ends'].forEach((edge,i)=>this.time(timing,(target==='day'?'Sunrise ':'Sunset ')+edge,range()[i],value=>{
        const next=range();next[i]=value;
        draft[name]={...clock(next[target==='day'?0:1]),ramp:(next[1]-next[0]+1440)%1440};
      }));
      if(target==='night'&&this.fixture.night_shutoff){
        this.toggle(timing,'Switch the light off at night',Boolean(draft.sleep),on=>{draft.sleep=on?this.raw.auto.sleep||clock(1320):null;});
        if(draft.sleep)this.time(timing,'Night lighting off',minutes(draft.sleep),value=>{draft.sleep=clock(value);});
      }
      const levels=draft[target+'_levels'];this.channels(bank,target,i=>levels[i],(i,value)=>{levels[i]=value;});
    }
  }
  renderProfessional(body){
    const points=this.draft.professional,point=points[this.selected],[minimum,maximum]=this.fixture.professional_points;
    if(this.isDirty()){points.sort((a,b)=>a.minute-b.minute);this.selected=points.indexOf(point);}
    element(body,'div','section-title','Scheduled timepoints');
    const list=element(body,'div','points');list.setAttribute('aria-label','Timepoints');
    const buttons=points.map((item,i)=>{
      const b=this.button(list,format(item.minute),()=>{this.selected=i;this.render();},false,'point'+(item===point?' active':''));
      b.setAttribute('aria-pressed',String(item===point));return b;
    });
    const actions=element(body,'div','actions');
    this.button(actions,'Add timepoint',()=>{
      let minute=(point.minute+60)%1440;while(points.some(item=>item.minute===minute))minute=(minute+1)%1440;
      this.selected=points.push({...point,minute})-1;this.render();
    },points.length>=maximum);
    this.button(actions,'Delete timepoint',()=>{points.splice(this.selected,1);this.selected=Math.min(this.selected,points.length-1);this.render();},points.length<=minimum);
    element(body,'p','note','The light stores '+minimum+' to '+maximum+' timepoints.');
    this.time(body,'Timepoint time',point.minute,value=>{point.minute=value;buttons[this.selected].textContent=format(value);});
    this.channels(body,'point',i=>point['channel_'+(i+1)],(i,value)=>{point['channel_'+(i+1)]=value;});
  }
  renderEffects(body){
    const items=this.draft.effects,limit=this.fixture.effect_windows;
    if(!items.length)element(body,'div','empty muted','No timed effect is stored on the light.');
    items.forEach((item,i)=>{
      const name='Timed effect '+(i+1),box=element(body,'div','bank channels');box.setAttribute('role','group');box.setAttribute('aria-label',name);
      this.toggle(box,limit>1?name:'Timed effect on',item.enabled,on=>{item.enabled=on;},name+' on');
      this.time(box,'Starts',parse(item.start),value=>{item.start=format(value);},name+' starts');
      this.time(box,'Ends',parse(item.end),value=>{item.end=format(value);},name+' ends');
      const effect=this.input(box,'select','Effect',name+' effect');
      for(const option of new Set([...this.fixture.effect_options,item.effect]))effect.add(new Option(option));
      effect.value=item.effect;effect.onchange=()=>{item.effect=effect.value;this.updateFooter();};
      const days=element(box,'div','days');
      for(const day of DAYS){
        const on=item.weekdays.includes(day),taken=items.some(other=>other!==item&&other.weekdays.includes(day));
        this.toggle(days,day[0].toUpperCase()+day.slice(1,3),on,checked=>{item.weekdays=DAYS.filter(d=>d===day?checked:item.weekdays.includes(d));},name+' '+day,taken&&!on);
      }
      if(limit>1){const el=this.button(box,'Delete',()=>{items.splice(i,1);this.render();});el.dataset.key='Delete '+name;el.setAttribute('aria-label',el.dataset.key);}
    });
    if(items.length<limit)this.button(element(body,'div','actions'),'Add timed effect',()=>{items.push({start:'20:00',end:'20:30',effect:this.fixture.effect_options[0],weekdays:[],enabled:true});this.render();});
    element(body,'p','note',limit>1?'The light stores up to '+limit+' timed effects, with each weekday in one of them only.':'The light stores one timed effect. It can be switched off, not deleted.');
  }
  updateFooter(){
    const select=this.shadowRoot.querySelector('[data-key="Load a schedule"]');if(select?.value&&!same(this.draft[this.mode],select.selectedOptions[0].schedule))select.value='';
    const footer=this.shadowRoot.querySelector('footer'),dirty=this.isDirty();footer.innerHTML='';
    element(footer,'span','status'+(dirty?' dirty':''),this.busy?'Working…':dirty?'Unsaved changes':this.fixture?'Read from fixture':'Not loaded');
    this.button(footer,'Reload',()=>this.load(true,true),!this.entry);
    this.button(footer,'Save changes',()=>this.save(),!dirty,'action primary');
  }
}
class FluvalScheduleColoursEditor extends HTMLElement {
  constructor(){super();this.attachShadow({mode:'open'});}
  setConfig(config){this.config=config;this.render();}
  set hass(value){this._hass=value;if(!this.started){this.started=true;FluvalScheduleColours.prototype.request.call(this,{type:'fluvalble/colour_editor_devices'},10000).then(devices=>{this.devices=devices;this.render();}).catch(error=>{this.error=error.message;this.render();});}}
  render(){
    this.shadowRoot.innerHTML='<style>'+css+'</style>';
    if(!this.devices){this.shadowRoot.append(document.createTextNode(this.error||'Loading Fluval lights…'));if(this.error){const retry=document.createElement('button');retry.textContent='Retry';retry.onclick=()=>{this.started=false;this.error='';this.hass=this._hass;};this.shadowRoot.append(retry);}return;}
    const label=document.createElement('label');label.textContent='Fluval light';const select=document.createElement('select');select.setAttribute('aria-label','Fluval light');
    select.add(new Option('Select a light',''));this.devices.forEach(d=>select.add(new Option(d.name,d.id)));select.value=this.config?.entry_id||'';
    select.onchange=()=>{this.config={...this.config,entry_id:select.value};this.dispatchEvent(new CustomEvent('config-changed',{detail:{config:this.config},bubbles:true,composed:true}));};
    label.append(select);this.shadowRoot.append(label);
  }
}
for(const [name,component] of [['fluval-schedule-colours-editor',FluvalScheduleColoursEditor],['fluval-schedule-colours',FluvalScheduleColours]])if(!customElements.get(name))customElements.define(name,component);
window.customCards=window.customCards||[];
if(!window.customCards.some(x=>x.type==='fluval-schedule-colours'))window.customCards.push({type:'fluval-schedule-colours',name:'Fluval schedule colours',description:'Edit the schedules and timed effects stored on a light.',preview:false});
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
