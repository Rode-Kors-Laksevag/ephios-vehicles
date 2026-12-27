const {createApp, ref, computed, watch} = Vue

function formatHourOrZero(time_string, pickHour=false) {
    if (time_string && pickHour) {
        return [time_string.slice(0,2), time_string.slice(3,5), 0]
    }
    return [0, 0, 0]
}

function localDate(date) {
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
}

document.addEventListener('DOMContentLoaded', (event) => {
    createApp({
        setup() {
            const pickHour = JSON.parse(document.getElementById("pick_hour").value);
            const original_start = document.getElementById("original_start").value
            // A saved schedule starts on its form's start date and may repeat without end.
            const startInput = document.getElementById(document.getElementById("start_input").value)
            const endless = Boolean(startInput)
            const original_date = startInput ? startInput.value : original_start.slice(0, 10)
            const original_time = original_start.slice(11, 19)
            const DTSTART = ref(original_date)
            startInput?.addEventListener("change", () => DTSTART.value = startInput.value)
            const DTSTART_TIME = ref(pickHour ? original_time : "")
            const initial = document.getElementById("initial_rrule").value
            const saved = initial ? rrule.rrulestr(initial, {forceset: true}) : new rrule.RRuleSet()
            const rules = ref(saved.rrules().map(savedRule))
            const dates = ref(saved.rdates().map(date => ({date: localDate(date), time: ""})))
            const changed = ref(false)
            watch([rules, dates], () => changed.value = true, {deep: true})
            const weekdays = [gettext("Monday"), gettext("Tuesday"), gettext("Wednesday"), gettext("Thursday"), gettext("Friday"), gettext("Saturday"), gettext("Sunday")]
            const frequency_strings = [
                [gettext("year"), gettext("years")],
                [gettext("month"), gettext("months")],
                [gettext("week"), gettext("weeks")],
                [gettext("day"), gettext("days")],
                [gettext("hour"), gettext("hours")],
            ]
            const frequencies = rrule.Frequency
            const months = [
                {id: 1, short: gettext("Jan"), long: gettext("January")},
                {id: 2, short: gettext("Feb"), long: gettext("February")},
                {id: 3, short: gettext("Mar"), long: gettext("March")},
                {id: 4, short: gettext("Apr"), long: gettext("April")},
                {id: 5, short: gettext("May"), long: gettext("May")},
                {id: 6, short: gettext("Jun"), long: gettext("June")},
                {id: 7, short: gettext("Jul"), long: gettext("July")},
                {id: 8, short: gettext("Aug"), long: gettext("August")},
                {id: 9, short: gettext("Sep"), long: gettext("September")},
                {id: 10, short: gettext("Oct"), long: gettext("October")},
                {id: 11, short: gettext("Nov"), long: gettext("November")},
                {id: 12, short: gettext("Dec"), long: gettext("December")}
            ]

            // A saved rule in the picker's terms; what the rule leaves out falls on the start's day.
            function savedRule({origOptions: options}) {
                const list = value => [].concat(value ?? [])
                const start = new Date(original_date)
                const days = list(options.byweekday)
                const rule = {
                    freq: options.freq,
                    interval: options.interval ?? 1,
                    byweekday: days.length ? days.map(day => day.weekday ?? day) : [(start.getUTCDay() + 6) % 7],
                    bysetpos: list(options.bysetpos)[0] ?? days[0]?.n ?? 1,
                    bymonthday: Math.max(...list(options.bymonthday), 0) || start.getUTCDate(),
                    bymonth: list(options.bymonth)[0] ?? start.getUTCMonth() + 1,
                    end_mode: options.count ? "COUNT" : options.until ? "UNTIL" : "",
                    count: options.count,
                    until: options.until && localDate(options.until),
                }
                if (rule.freq < rrule.Frequency.WEEKLY) {
                    rule.month_mode = days.length ? "bysetpos" : "bymonthday"
                    rule.byweekday = rule.byweekday[0]
                }
                return rule
            }

            async function addRule() {
                rules.value.push({freq: rrule.RRule.WEEKLY, interval: 1, byweekday: [], end_mode: ""})
            }

            async function removeRule(rule) {
                rules.value.splice(rules.value.indexOf(rule), 1)
            }

            async function addDate() {
                dates.value.push({date: original_date, time: original_time});
            }

            async function removeDate(date) {
                dates.value.splice(dates.value.indexOf(date), 1)
            }

            function frequencyString(rule) {
                return frequency_strings[rule.freq][Number(rule.interval) === 1 ? 0 : 1]
            }

            function occurrenceString(count) {
                return Number(count) === 1 ? gettext("occurrence") : gettext("occurrences")
            }

            async function freqChanged(rule){
                rule.byweekday = rule.freq >= rrule.Frequency.WEEKLY ? [] : 0;
                rule.bysetpos = 1;
                rule.bymonthday = 1;
                rule.bymonth = 1;
                delete rule.month_mode;
            }

            function isRuleValid(rule) {
                let isValid = true
                switch (rule.freq) {
                    case frequencies.WEEKLY:
                        isValid = isValid && rule.byweekday && rule.byweekday.length > 0
                        break
                    case frequencies.MONTHLY:
                        isValid = isValid && (rule.month_mode === "bymonthday" && rule.bymonthday || rule.month_mode === "bysetpos" && rule.bysetpos && rule.byweekday !== "")
                        break
                    case frequencies.YEARLY:
                        isValid = isValid && (rule.month_mode === "bymonthday" && rule.bymonthday && rule.bymonth || rule.month_mode === "bysetpos" && rule.bysetpos && rule.byweekday !== "" && rule.bymonth)
                        break
                }

                // DTSTART set
                isValid = isValid && DTSTART.value

                // end date set
                isValid = isValid && (endless && !rule.end_mode || rule.end_mode === "COUNT" && rule.count && rule.count > 0 || rule.end_mode === "UNTIL" && rule.until)

                return isValid
            }

            const rrule_set = computed(() => {
                let set = new rrule.RRuleSet()
                rules.value.forEach(rule => {
                    if (!isRuleValid(rule)) {
                        return
                    }
                    set.rrule(new rrule.RRule({
                        freq: rule.freq,
                        interval: rule.interval,
                        dtstart: rrule.datetime(...DTSTART.value.split("-"), ...formatHourOrZero(DTSTART_TIME.value, pickHour)),
                        byweekday: rule.month_mode === "bysetpos" || rule.freq === rrule.Frequency.WEEKLY ? rule.byweekday : undefined,
                        bymonthday: rule.month_mode === "bymonthday" ? rule.bymonthday : undefined,
                        bysetpos: rule.month_mode === "bysetpos" ? rule.bysetpos : undefined,
                        bymonth: rule.freq === rrule.Frequency.YEARLY ? rule.bymonth : undefined,
                        count: rule.end_mode === "COUNT" ? rule.count : undefined,
                        until: rule.end_mode === "UNTIL" && rule.until ? rrule.datetime(...rule.until.split("-"), ...formatHourOrZero(rule.UNTIL_TIME, pickHour)) : undefined,
                    }))
                })
                dates.value.forEach(date => {
                    if (date.date && (!pickHour || date.time)) {
                        set.rdate(rrule.datetime(...date.date.split("-"), ...formatHourOrZero(date.time, pickHour)))
                    }
                })
                return set
            })

            const computed_dates = computed(() => {
                return rrule_set ? rrule_set.value.all((date, i) => !endless || i < 100).map(date => {
                    return new Intl.DateTimeFormat('en-GB', {
                        dateStyle: 'short',
                        timeStyle: pickHour ? 'short' : undefined,
                        timeZone: "UTC",
                      }).format(date)
                }): []
            })

            const rrule_string = computed(() => {
                // An untouched saved schedule goes back as it was, even one the picker cannot show.
                return changed.value || !initial ? rrule_set.value.toString() : initial
            })

            return {
                rules,
                DTSTART,
                DTSTART_TIME,
                addRule,
                removeRule,
                addDate,
                removeDate,
                rrule_string,
                weekdays,
                months,
                dates,
                computed_dates,
                pickHour,
                frequencies,
                frequency_strings,
                frequencyString,
                occurrenceString,
                freqChanged,
                isRuleValid,
                endless,
            }
        }, delimiters: ['[[', ']]']
    }).mount('#vue_app');
});
