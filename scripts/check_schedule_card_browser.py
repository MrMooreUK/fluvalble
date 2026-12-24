"""Run isolated browser checks: python scripts/check_schedule_card_browser.py [chromium|firefox|webkit].

Requires Playwright and the chosen browser (Chromium when none is named) in the development environment.
No Home Assistant, Bluetooth device or user browser is contacted.
"""

import asyncio
import math
import sys
from pathlib import Path

from playwright.async_api import async_playwright


async def main():
    source = (Path(__file__).resolve().parents[1] / "custom_components/fluvalble/www/schedule-colours.js").read_text()
    async with async_playwright() as playwright:
        engine = sys.argv[1] if len(sys.argv) > 1 else "chromium"
        browser = await getattr(playwright, engine).launch(
            headless=True, args=["--no-sandbox"] if engine == "chromium" else []
        )
        for early in (True, False):
            page = await browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.set_content("<body></body>")
            if not early:
                await page.evaluate("customElements.define('home-assistant', class extends HTMLElement {})")
            await page.add_script_tag(content=source)
            if early:
                assert await page.evaluate("!window.customCards && !customElements.get('fluval-schedule-colours')")
                # Model the registry handover installed by HA's scoped registry.
                # The real HA 2026.9.2 image was also used to reproduce the race.
                await page.evaluate("""() => {
                    const native=customElements, definitions=new Map();
                    Object.defineProperty(window,'customElements',{value:{
                        get:name=>definitions.get(name),
                        define:(name,component)=>{native.define(name,component);definitions.set(name,component);}
                    }});
                    customElements.define('home-assistant', class extends HTMLElement {});
                }""")
            await page.wait_for_function("!!customElements.get('fluval-schedule-colours')")
            result = await page.evaluate("""async () => {
                const metadata=window.customCards[0];
                const Card=customElements.get(metadata.type);
                // HA's picker awaits this before replacing its spinner.
                const config=await Card.getStubConfig();
                const card=document.createElement(metadata.type);
                const calls=[];
                card.setConfig(config);
                card.hass={callWS:async message=>{
                    calls.push(message);
                    return {refresh_ok:null,fixture:{channels:[]},colour_editor:{auto:null,professional:null}};
                }};
                document.body.append(card);
                const pickerRequests=calls.length;
                card.setConfig({entry_id:'fixture'});
                await new Promise(resolve=>setTimeout(resolve,0));
                return {config,pickerRequests,calls,busy:card.busy};
            }""")
            assert result["config"]["type"] == "custom:fluval-schedule-colours"
            assert result["pickerRequests"] == 0
            assert len(result["calls"]) == 1 and result["calls"][0]["refresh"] is False
            assert result["busy"] == ""
            for count in (4, 5):
                await page.evaluate(
                    """count => {
                    const card=document.querySelector('fluval-schedule-colours');
                    card.fixture={mode:'automatic',channels:Array.from({length:count},(_,i)=>'Emitter '+(i+1)),
                        effect_options:[],effect_windows:0,professional_points:[4,12],night_shutoff:true};
                    card.library={factory:{auto:{},professional:{}},saved:{auto:{},professional:{}}};
                    card.raw={
                        auto:{sunrise:{hour:23,minute:30,ramp:60},sunset:{hour:18,minute:15,ramp:45},
                              sleep:{hour:22,minute:0},day_levels:Array(count).fill(50),night_levels:Array(count).fill(5)},
                        professional:[30,480,900,1380].map(minute=>Object.assign({minute},
                            Object.fromEntries(Array.from({length:count},(_,i)=>['channel_'+(i+1),(i+1)*10]))))
                    };
                    card.mode='automatic';card.render();
                }""",
                    count,
                )
                assert await page.locator(".chart polyline").count() == count
                await page.get_by_role("button", name="Sunrise", exact=False).click()
                assert await page.get_by_label("Start time", exact=True).input_value() == "23:30"
                assert await page.get_by_label("End time", exact=True).input_value() == "00:30"
                await page.keyboard.press("Escape")
                assert await page.locator("dialog").count() == 0
                await page.evaluate("""() => {
                    const card=document.querySelector('fluval-schedule-colours');card.mode='professional';card.render();
                }""")
                await page.get_by_role("button", name="Time point 2, 08:00", exact=False).click()
                assert await page.get_by_label("Start time", exact=True).input_value() == "08:00"
                assert await page.locator("dialog .dot").count() == count
                await page.keyboard.press("Escape")
            await page.add_script_tag(content=source)
            assert await page.evaluate("window.customCards.length") == 1
            await page.evaluate("""() => {
                const card=document.querySelector('fluval-schedule-colours');
                const editor=document.createElement('fluval-schedule-colours-editor');
                editor.devices=[{id:'fixture',name:'Fish tank'},{id:'other',name:'Reef'}];
                editor.setConfig({entry_id:'fixture',title:'My tank'});
                editor.addEventListener('config-changed',event=>{window.savedConfig=event.detail.config;});
                document.body.append(editor);
                card.setConfig({entry_id:'fixture',title:'My tank'});
            }""")
            assert await page.locator("h2").inner_text() == "My tank"
            await page.get_by_label("Fluval light", exact=True).select_option("other")
            assert await page.evaluate("window.savedConfig") == {"entry_id": "other", "title": "My tank"}
            saves = await page.evaluate("""async () => {
                const card=document.querySelector('fluval-schedule-colours'),calls=[];
                const old=card.raw.professional,changed=old.with(0,{...old[0],minute:45});
                card._hass={callWS:async message=>{calls.push(structuredClone(message));return {schedule:changed};}};
                const saved=await card.save('professional',changed);
                const success={saved,calls:calls.length,baseline:calls[0].baseline[0].minute,shown:card.raw.professional[0].minute};
                card._hass={callWS:async ()=>{throw Error('Readback did not confirm');}};
                const refused=await card.save('professional',old);
                const failure={saved:refused,message:card.message,shown:card.raw.professional[0].minute};
                let finish;
                card._hass={callWS:()=>new Promise(resolve=>finish=resolve)};
                const pending=card.save('professional',old);
                // The card is pointed at another light while the old answer is pending.
                card._hass=undefined;card.setConfig({entry_id:'different-fixture'});
                finish({schedule:old});
                return {success,failure,stale:{saved:await pending,raw:card.raw,message:card.message,busy:card.busy}};
            }""")
            assert saves["success"] == {"saved": True, "calls": 1, "baseline": 30, "shown": 45}
            assert saves["failure"] == {"saved": False, "message": "Readback did not confirm", "shown": 45}
            assert saves["stale"] == {"saved": False, "raw": {}, "message": "", "busy": ""}, saves["stale"]
            # The Man screen with entity states, as Home Assistant gives them to the card.
            await page.evaluate("""() => {
                const ids=[1,2,3,4,5].map(i=>'number.c'+i);
                window.card=document.querySelector('fluval-schedule-colours');window.calls=[];
                window.refusal='Write sent, but readback failed. Reload to confirm the result';window.readable=true;
                window.auto={sunrise:{hour:6,minute:0,ramp:60},sunset:{hour:18,minute:0,ramp:60},sleep:null,
                    day_levels:[50,50,50,50,50],night_levels:[5,5,5,5,5]};
                window.light=(levels,mode='manual',admin=true,stored=auto)=>{
                    // The integration switches the light off when every channel is 0.
                    const power=levels.some(Boolean)?'on':'off';
                    const states={'light.l':{state:power,attributes:{}},'select.m':{state:mode,attributes:{}}};
                    levels.forEach((level,i)=>{states[ids[i]]={state:String(level),attributes:{}};});
                    const fixture={mode,channels:ids.map((_,i)=>'Emitter '+(i+1)),effect_options:[],effect_windows:0,
                        professional_points:[4,12],night_shutoff:true,
                        entities:{light:'light.l',mode:'select.m',channels:ids,presets:[],device_id:'device'}};
                    const library={factory:{auto:{},professional:{}},saved:{auto:{},professional:{}}};
                    // The setter is what makes the card follow a mode that was changed elsewhere.
                    card.hass={states,user:{is_admin:admin},
                        callService:async(domain,service,data)=>{calls.push({service,...data});},
                        callWS:async message=>{
                            calls.push(message);
                            if(message.type==='fluvalble/save_schedule')throw Error(refusal);
                            return {refresh_ok:readable,fixture,library,colour_editor:{auto:stored,professional:null}};
                        }};
                };
                window.sent=()=>calls.filter(call=>call.service==='set_channels')
                    .map(call=>ids.map((_,i)=>call['channel_'+(i+1)]));
            }""")
            ring, chart = page.locator(".page .ring"), page.locator(".chart")

            async def show(screen, *light):
                await page.evaluate("values=>{calls.length=0;light(...values);}", list(light))
                await screen.wait_for()
                await page.wait_for_function("!card.busy")

            async def sent(count=1):
                await page.wait_for_function("count=>sent().length===count", arg=count)
                await page.wait_for_function("!card.busy")
                return await page.evaluate("sent()")

            # With no channel selected the dial keeps the mix.
            await show(ring, [0, 0, 0, 100, 4])
            await ring.press("ArrowDown")
            assert await sent() == [[0, 0, 0, 99, 4]]
            # Turned all the way down and up again, the mix is the one from before, also after Reload.
            await show(ring, [100, 50, 30, 5, 4])
            await ring.press("Home")
            assert await sent() == [[0] * 5]
            await show(ring, [0] * 5)
            assert await page.evaluate("card.load()")
            await ring.press("End")
            assert await sent() == [[100, 50, 30, 5, 4]]
            # A fast drag is followed.
            await show(ring, [10] * 5)
            box = await ring.bounding_box()

            def at(level):
                angle = math.radians(135 + level * 2.7)
                return box["x"] + 147.5 + 112.5 * math.cos(angle), box["y"] + 147.5 + 112.5 * math.sin(angle)

            await page.mouse.move(*at(10))
            await page.mouse.down()
            for level in (45, 60, 75):
                await page.mouse.move(*at(level))
            await page.mouse.up()
            assert await sent() == [[75] * 5]
            # A jump through the gap at the bottom is not a turn of the dial.
            await show(ring, [40] * 5)
            await page.mouse.move(*at(40))
            await page.mouse.down()
            await page.mouse.move(*at(300 / 2.7))
            await page.mouse.up()
            assert await page.evaluate("[sent().length,card.adjusting]") == [0, None]
            # A mode changed elsewhere takes the dial away: the change under way is not sent, by drag or by key.
            await show(ring, [10] * 5)
            await page.mouse.move(*at(10))
            await page.mouse.down()
            await page.mouse.move(*at(50))
            await show(chart, [10] * 5, "automatic")
            await page.mouse.up()
            assert await page.evaluate("[sent().length,card.adjusting]") == [0, None]
            await show(ring, [10] * 5)
            await ring.press("ArrowDown")
            await show(chart, [10] * 5, "automatic", False)
            await page.wait_for_timeout(700)
            assert await page.evaluate("[sent().length,card.adjusting]") == [0, None]
            assert await page.get_by_text("Only an administrator").count() == 1
            # ...and the dial works again afterwards.
            await show(ring, [10] * 5)
            await ring.press("ArrowUp")
            assert await sent() == [[11] * 5]
            # Escape while a dialog's dial is being turned leaves no change under way behind.
            await show(chart, [10] * 5, "automatic")
            await page.get_by_role("button", name="Day light", exact=False).click()
            await page.locator("dialog .ring").press("ArrowUp")
            await page.keyboard.press("Escape")
            assert await page.evaluate("[card.dialogs.length,card.adjusting]") == [0, None]
            # A write the light did not confirm: the card reads the light again and shows what it has.
            unconfirmed = await page.evaluate("""async () => {
                const changed={...auto,sleep:{hour:22,minute:0}};
                light([10,10,10,10,10],'automatic',true,changed);
                const saved=await card.save('auto',changed);
                return {saved,read:calls.at(-1).refresh,shown:card.raw.auto.sleep,message:card.message};
            }""")
            assert unconfirmed == {
                "saved": False,
                "read": True,
                "shown": {"hour": 22, "minute": 0},
                "message": "The light did not confirm the change. The card now shows what the light has stored; check it.",
            }, unconfirmed
            # ...and says so when the light cannot be read either.
            unread = await page.evaluate("""async () => {
                readable=false;await card.save('auto',{...auto,sleep:{hour:23,minute:0}});readable=true;
                return card.message;
            }""")
            assert unread.startswith("The light did not confirm the change and could not be read again."), unread
            # After a readback that shows something else the dialog stays, and the card shows what Home Assistant has.
            await show(chart, [10] * 5, "automatic")
            await page.get_by_role("button", name="Day light", exact=False).click()
            unsure = await page.evaluate("""async () => {
                const changed={...auto,sleep:{hour:21,minute:0}};
                refusal='Fixture readback did not confirm the saved schedule. Reload before retrying';
                light([10,10,10,10,10],'automatic',true,changed);
                const saved=await card.save('auto',{...auto,sleep:{hour:20,minute:0}},'',auto);
                const result={saved,read:calls.at(-1).refresh,shown:card.raw.auto.sleep,dialogs:card.dialogs.length,
                    message:card.message};
                // Putting the old value back is a change as well: the light has something else now.
                const saves=()=>calls.filter(call=>call.type==='fluvalble/save_schedule').length,before=saves();
                await card.save('auto',auto,'',auto);
                return {...result,again:saves()-before};
            }""")
            assert unsure == {
                "saved": False,
                "read": False,
                "shown": {"hour": 21, "minute": 0},
                "dialogs": 1,
                "message": "The light did not confirm the change. The card shows what the light has stored; you can save again.",
                "again": 1,
            }, unsure
            await page.keyboard.press("Escape")
            # A card that leaves the page stops its preview clock, and offers Preview again when it is put back.
            assert await page.evaluate("""() => {
                card.previewTimer=setInterval(()=>{},1e6);card.render();
                const stop=Boolean(card.shadowRoot.querySelector('.bar .active')),next=card.nextSibling;
                card.remove();document.body.insertBefore(card,next);
                return [stop,card.previewTimer,Boolean(card.shadowRoot.querySelector('.bar .active'))];
            }""") == [True, None, False]
            # The popup of the light entity is this card, also when a second integration shares the device.
            # Other lights, other entities and other views of the standard popup pass untouched.
            passed = await page.evaluate("""() => {
                const home=document.body.appendChild(document.createElement('home-assistant'));window.passed=[];
                const mine={platform:'fluvalble',device_id:'device'};
                home.hass={...card._hass,entities:{'light.l':mine,'select.m':mine,'light.x':{platform:'hue',device_id:'device'}},
                    devices:{device:{config_entries:['other','fixture']}},
                    callWS:async message=>message.type==='fluvalble/colour_editor_devices'
                        ?[{id:'fixture',name:'Fish tank'}]:card._hass.callWS(message)};
                window.addEventListener('hass-more-info',event=>passed.push(event.detail));
                window.tap=detail=>home.dispatchEvent(new CustomEvent('hass-more-info',{detail,bubbles:true,composed:true}));
                const others=[{entityId:'light.x'},{entityId:'select.m'},{entityId:'light.l',view:'settings'},{entityId:null}];
                others.forEach(tap);
                const untouched=JSON.stringify(passed)===JSON.stringify(others)&&!document.querySelector('dialog');
                // Two taps before the light is found open one popup.
                tap({entityId:'light.l',view:'info'});tap({entityId:'light.l',view:'info'});
                return [untouched,passed.length];
            }""")
            assert passed == [True, 4], passed
            popup = page.locator("dialog > fluval-schedule-colours")
            await popup.wait_for()
            await page.wait_for_timeout(100)
            assert await popup.count() == 1
            assert await popup.evaluate("card=>card.entry") == "fixture"
            await page.get_by_role("button", name="Standard view").click()
            await page.wait_for_function("!document.querySelector('dialog')")
            assert await page.evaluate("passed.at(-1)") == {
                "entityId": "light.l",
                "view": "info",
                "fluvalStandard": True,
            }
            assert errors == []
            await page.close()
        await browser.close()
    print(
        f"PASS in {engine}: registration, picker, cached selection, 4/5-channel layouts, editor, confirmed, failed and "
        "unconfirmed saves, stale responses, dial mix, fast drag, mode changed elsewhere, administrator note, popup"
    )


asyncio.run(main())
