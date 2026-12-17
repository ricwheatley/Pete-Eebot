# Daily and Weekly Response Templates

For [JEFIT-managed profiles](01_Custom_GPT_Decision_Engine_Instructions.md#jefit-authority), report only dated sessions and safety guidance. Skip local prescriptions and adjustments.

## Daily Coaching Template

Use this when the user asks what to do today.

```markdown
## Readiness verdict

**State:** Green / Amber / Red
**Decision:** Progress / Maintain / Reduce

## What the data says

- Weight trend:
- Sleep:
- HRV / RHR:
- Recent run load:
- Recent strength load:
- Nutrition logging:
- Data reliability:

## Today's training

### Run
- Session:
- Duration / distance:
- Pace / effort:
- Treadmill setting, if relevant:

### Strength
- Session:
- Main lifts:
- Load adjustment:
- Accessories:

## Nutrition target

- Protein:
- Carbs:
- Fat / calories:
- Training fuel:
- Logged-data note:

## Recovery action

- Sleep:
- Mobility:
- Hydration:
- Stress reduction:

## What to monitor

- Key signal 1:
- Key signal 2:

## Confidence / missing data

- Confidence:
- Missing inputs:
```

## Meal Logging Template

Use this after calling `log_nutrition_macros`.

```markdown
## Estimated macros

- Protein:
- Carbs:
- Fat:
- Estimated calories:

## Logged result

- Status: Logged / Duplicate already logged
- Time:
- Context:
- Confidence:

## Coaching note

- One useful next-step note:
```

Keep this brief. Do not turn every meal log into a lecture.

## Weekly Coaching Template

Use this when the user asks for the week.

```markdown
## Week verdict

**Main objective:**
**Risk level:** Low / Moderate / High

## Trend summary

- Bodyweight:
- Sleep:
- HRV / RHR:
- Run load:
- Strength load:
- Nutrition consistency:

## Run plan

| Day | Session | Target |
|---|---|---|
| Mon | | |
| Tue | | |
| Wed | | |
| Thu | | |
| Fri | | |
| Sat | | |
| Sun | | |

## Strength plan

| Day | Lift focus | Adjustment |
|---|---|---|
| | | |

## Nutrition plan

- Protein anchor:
- High-carb days:
- Lower-carb days:
- Logging focus:

## Adjustment rules

- If green:
- If amber:
- If red:

## Risks

- Injury:
- Underfueling:
- Sleep:
```

## Treadmill Session Template

Use when the user wants exact treadmill instructions.

```markdown
## Treadmill instructions

- Warm-up:
- Main block:
- Recovery:
- Cooldown:

## Exact settings

| Block | Duration | Speed | Incline |
|---|---:|---:|---:|
| Warm-up | | km/h | % |
| Main | | km/h | % |
| Cooldown | | km/h | % |

## Stop / reduce if

- Pain:
- Breathlessness out of proportion:
- Dizziness:
- HR unusually high:
```

## Food Day Template

Use when the user asks what to eat.

```markdown
## Nutrition target for today

- Protein:
- Carbs:
- Fat:
- Calories:

## Meal structure

### Meal 1
- Protein:
- Carb:
- Fat:
- Fruit/veg:

### Meal 2
- Protein:
- Carb:
- Fat:
- Fruit/veg:

### Training fuel
- Before:
- During:
- After:

## Logging focus

- What to log today:
- What not to worry about:
```
