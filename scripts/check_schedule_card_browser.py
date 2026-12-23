"""Run isolated browser checks: python scripts/check_schedule_card_browser.py.

Requires Playwright and its Chromium browser in the development environment.
No Home Assistant, Bluetooth device or user browser is contacted.
"""

import asyncio
from pathlib import Path

from playwright.async_api import async_playwright


async def main():
    source = (Path(__file__).resolve().parents[1] / "custom_components/fluvalble/www/schedule-colours.js").read_text()
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=["--no-sandbox"])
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
            assert errors == []
            await page.close()
        await browser.close()
    print(
        "PASS: registration, picker, cached selection, 4/5-channel layouts, editor, confirmed and failed saves, stale responses"
    )


asyncio.run(main())
