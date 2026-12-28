"""Headless verification of the optional card; no live Home Assistant."""

import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright


async def main():
    source = (Path(__file__).resolve().parents[1] / "custom_components/fluvalble/www/schedule-colours.js").read_text()
    assert "hass-more-info" not in source, "The optional card must not replace Home Assistant's standard popup"
    engine = sys.argv[1] if len(sys.argv) > 1 else "chromium"
    async with async_playwright() as p:
        b = await getattr(p, engine).launch(headless=True)
        for early in (True, False):
            page = await b.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.set_content("<body></body>")
            if not early:
                await page.evaluate("customElements.define('home-assistant',class extends HTMLElement{})")
            await page.add_script_tag(content=source)
            if early:
                assert await page.evaluate("!customElements.get('fluval-schedule-colours')")
                await page.evaluate("customElements.define('home-assistant',class extends HTMLElement{})")
            await page.wait_for_function("!!customElements.get('fluval-schedule-colours')")
            for count in (4, 5):
                await page.evaluate(
                    """async count=>{
                    document.body.innerHTML='';
                    window.card=document.createElement('fluval-schedule-colours');window.calls=[];
                    card.setConfig({entry_id:'fixture'});document.body.append(card);
                    const raw={auto:{sunrise:{hour:23,minute:30,ramp:60},sunset:{hour:18,minute:15,ramp:45},
                        sleep:null,day_levels:Array(count).fill(50),night_levels:Array(count).fill(5)},
                        professional:[30,480,900,1380].map(minute=>Object.assign({minute},
                        Object.fromEntries(Array.from({length:count},(_,i)=>['channel_'+(i+1),50])))),effects:[]};
                    const library={factory:{auto:{Day:raw.auto},professional:{}},saved:{auto:{},professional:{}}};
                    card._hass={callWS:async msg=>{
                        calls.push(structuredClone(msg));
                        if(msg.type==='fluvalble/save_schedule')return {schedule:structuredClone(msg.value)};
                        if(msg.type==='fluvalble/store_schedule'){
                            library.saved[msg.schedule][msg.name]=msg.value;return {library};
                        }
                        return {fixture:{mode:'automatic',channels:Array.from({length:count},(_,i)=>'Emitter '+i),
                            professional_points:[4,12],night_shutoff:true,effect_windows:1,effect_options:['Lightning']},
                            library,colour_editor:raw,refresh_ok:true};
                    },callService:async(...args)=>calls.push(args)};
                    await card.load(false,false);
                }""",
                    count,
                )
                assert await page.get_by_label("Sunrise starts", exact=True).input_value() == "23:30"
                assert await page.get_by_label("Sunrise ends", exact=True).input_value() == "00:30"
                assert await page.locator("input[type=range]").count() == count * 2
                assert await page.locator("details").evaluate_all("(els)=>els.map(e=>e.open)") == [False, False]
                await page.locator("summary").filter(has_text="Day").click()
                await page.evaluate("card.render()")
                assert await page.locator("details").first.evaluate("(e)=>e.open")
                await page.get_by_role("button", name="Professional", exact=True).click()
                assert await page.get_by_label("Timepoint time").input_value() == "00:30"
                await page.get_by_role("button", name="Add timepoint", exact=True).click()
                assert await page.locator(".point").count() == 5
                await page.get_by_role("button", name="Delete timepoint", exact=True).click()
                assert await page.locator(".point").count() == 4
                await page.get_by_role("button", name="Automatic", exact=True).click()
                await page.evaluate("card.draft.auto.day_levels[0]=60;card.render()")
                await page.get_by_role("button", name="Save changes", exact=True).click()
                await page.wait_for_function("!card.busy")
                assert await page.evaluate("card.raw.auto.day_levels[0]") == 60
                await page.evaluate("card.store('My day',card.draft.auto)")
                await page.wait_for_function("!card.busy")
                assert await page.evaluate("!!card.library.saved.auto['My day']")
                for label, service in (
                    ("Preview on light", "preview_native_schedule"),
                    ("Stop preview", "stop_preview"),
                ):
                    await page.get_by_role("button", name=label, exact=True).click()
                    await page.wait_for_function("!card.busy")
                    assert await page.evaluate("calls.at(-1)[1]") == service
                await page.get_by_role("button", name="Timed effects", exact=True).click()
                await page.get_by_role("button", name="Add timed effect", exact=True).click()
                assert await page.get_by_label("Timed effect 1 starts", exact=True).input_value() == "20:00"
                assert await page.get_by_label("Timed effect 1 sunday", exact=True).count() == 1
                await page.evaluate("card._hass.callWS=async()=>{throw Error('Readback failed')};card.save()")
                await page.wait_for_function("!card.busy")
                assert await page.evaluate("card.isDirty()")
                assert "Readback failed" in await page.locator("ha-card").inner_text()
            await page.add_script_tag(content=source)
            assert await page.evaluate("window.customCards.length") == 1
            assert errors == [], errors
            await page.close()
        await b.close()
    print(
        f"PASS {engine}: registration, 4/5-channel Auto/Pro, timepoints, named schedules, preview, effects, failed saves"
    )


if __name__ == "__main__":
    asyncio.run(main())
