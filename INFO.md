# Welcome to HackFJFI

**When:** 4.-7. 12. 2026
**Where:** Vector Space NTK

## Where to find things

Join the official [Discord server](https://discord.gg/9Neur4YZK) to check the current information and announcements.

## Schedule

**Fri 4. 12.** (Vector Space)

- 15:00–16:00 Registration, refreshments
- 16:00–17:50 Opening, rules, tasks
- 17:50–20:00 Task choice, consultations
- 20:00+ Work on site or remotely

**Sat 5. 12.** (Vector Space, NTK or your own space)

- All day: work, Discord support, refreshments
- **23:59 Project deadline**

**Sun 6. 12.** (online, NTK or your own space)

- 09:00–16:00 Technical review
- 16:00 Finalists announced
- **23:59 Finalists: final presentation due**

**Mon 7. 12.** (Vector Space)

- 12:30 Finalists arrive, tech check
- 13:00 Finals open (5 min talk + 5 min Q&A)
- 13:10–15:00 Presentations 1
- 15:00–15:30 Coffee break
- 15:30–17:20 Presentations 2
- 17:20–18:00 Jury meets
- 18:00–19:00 Results and prizes
- 19:00+ Afterparty

## Competition format

1. **Choose a task**: after the tasks are introduced, each team chooses one. You can discuss the tasks with the jury and task guarantors.
2. **Build your solution**: work on site or remotely.
3. **Technical review**: the jury reviews the solutions and chooses **four finalist teams for every task**.
4. **Prepare for the finals**: finalists submit their presentation.
5. **Finals**: each finalist team has presents their work.

## How to submit your project

Push your project to the `main` branch of your team's GitHub repository before the deadline.

- **GitHub account:** you need one to work on the project
- **Team captains:** fill in the form from our email. We'll give you access to the repository. Add your teammates via Settings > Collaborators and teams > Add people
- **Teammates:** your captain adds you to the repository. Accept the invitation to get access

- **Code:** keep it readable and add comments
- **README:** explain the whole repository and the code in detail
- **Licence:** your project is released under the [MIT License](<https://opensource.org/license/mit>)

## Final presentations

The four finalist teams for each task must submit their presentation as a **PDF** through [this form](<https://forms.gle/zpjmAa4spetNVw5ZA>).

- **Finalists announced:** Sunday, 6. 12. at 16:00
- **Finals:** Monday, 7. 12. from 13:00 at Vector Space
- **Format:** 5 minutes for the presentation + 5 minutes for questions

## Git tips

- Get your repo: `git clone <repo link>`
- Before you start working: `git pull`
- Keep your local repository up to date with the remote repository
- Save and share: check `git status`, then run `git add .`, `git commit -m "What you changed"` and `git push`
- Commit small and often, with clear messages
- Work on a branch: `git switch -c my-feature`, first push with `git push -u origin my-feature`, then merge through a pull request
- Never commit passwords, API keys or `.env` files. If you pushed one, revoke it right away
- Don't force push to `main`
- Don't wait until the last minute: your final work must be pushed and merged into `main` before the deadline

## Git tutorials

- [Git in 100 seconds](<https://www.youtube.com/watch?v=hwP7WQkmECE>) (Fireship)
- [Git and GitHub crash course](<https://www.youtube.com/watch?v=RGOj5yH7evk>) (freeCodeCamp)
- [Learn Git in 1 hour](<https://www.youtube.com/watch?v=8JJ101D3knE>) (Programming with Mosh)
- [Git branches tutorial](<https://www.youtube.com/watch?v=e2IbNHi4uCI>) (freeCodeCamp)
**For more in depth:** [MIT: version control](<https://missing.csail.mit.edu/2026/version-control/>)

## Writing good code

**Keep it readable**

- Use clear names: `total_price` is better than `tp`
- Keep functions short, with one job each
- Reuse code instead of copy-pasting it, where it makes sense
- Comment to explain why, not what is already obvious
- Delete unused and commented-out code

**Document complex functions**
Add a docstring (or your language's equivalent) explaining what the function does, its inputs, its result and anything surprising.

**Use type annotations when helpful**
They make inputs and outputs easier to understand.

## Linters and formatters

A **linter** finds likely mistakes and bad practices. A **formatter** keeps code style consistent.

- **Python:** Ruff
- **JavaScript / TypeScript:** ESLint and Prettier
- **Other languages:** use their common tools
Most IDEs have extensions or built-in support for these tools.

## Good practices

- **Start simple:** build a working version first, then add features
- **Organise your project:** group related code into clearly named files and folders
- **Handle errors:** check user input and external data, and don't silently ignore errors
- **Test as you go:** check important features, invalid input and edge cases
- **Protect secrets:** keep API keys and passwords out of your code and Git. Share an `.env.example` without real values
- **List dependencies:** use files such as `pyproject.toml`, `requirements.txt` or `package.json`, and commit lock files if your tool creates them
- **Avoid personal paths:** your project shouldn't depend on files that exist only on your computer
- **Understand your code:** check anything copied or AI-generated, and follow the licences of code you reuse
- **Consider using [uv](<https://docs.astral.sh/uv/>)**: it manages your project's Python version, virtual environment and packages.
- **Don't commit:** `.venv/`
