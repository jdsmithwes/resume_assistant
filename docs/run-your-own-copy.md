# Run your own copy of Jam's Resume Tool: step-by-step guide

This guide is for people who have never done anything like this before. No coding is needed. You
will copy and paste one line, and everything else is clicking.

**What you get:** the full Resume Tool running on your own computer, with no daily limit. Your
resumes are saved on your computer, not on anyone's website.

**What it costs:** the app is free. Each time it uses Claude (the AI that writes and reviews your
resume), Anthropic charges your Claude account a small amount. You set a spending cap, so it can
never cost more than you choose.

**Time needed:** about 20 minutes the first time. After that, starting it takes two clicks.

**You need:** a Mac or Windows PC, an internet connection, and a payment card for your Claude account.

> Already comfortable with Docker and terminals? The short version is in the
> [README](../README.md#run-your-own-copy).

---

## Part 1: Get your Claude API key (about 10 minutes)

An "API key" is a long password that lets the app use Claude on your account. You make it once.

1. Go to **[console.anthropic.com](https://console.anthropic.com)** and click **Sign up**. Use your
   email address, then open the confirmation email and follow its link.
2. Add credit so the key works: open **Billing** (in the menu or under Settings) and buy a small
   amount of credit. The smallest amount offered is plenty to start.
3. Set a spending cap: in **Limits** (under Settings), set a **monthly spend limit**, for example $10.
   Claude stops working for the month once you reach it, so you can never be surprised by a bill.
4. Create the key: open **API keys** and click **Create key**. Name it `resume tool` and click **Create**.
5. Click **Copy** next to the new key. It starts with `sk-ant-`.
6. Paste it somewhere safe for the next few minutes, such as a note on your computer.
   **The key is only shown once.** If you lose it, just create another one.

> **Keep your key private.** Anyone who has it can spend your Claude credit. Don't post it, email it
> or include it in screenshots. If it ever leaks, delete it in **API keys** and create a new one.

*Menu names on the Anthropic site change from time to time. If something is in a different place,
look for the same words (Billing, Limits, API keys) in the menu or Settings.*

---

## Part 2: Install Docker Desktop (about 5 minutes)

Docker Desktop is a free program that runs ready-made apps like this one, without installing
anything else.

1. Go to **[docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop/)**
   and click **Download Docker Desktop**. Choose the version for your computer:
   - **Mac:** pick **Apple Silicon** or **Intel**. Not sure? Click the Apple menu  → **About This Mac**.
     If it says **Chip: Apple M1/M2/M3/M4…**, choose Apple Silicon. If it says **Processor: Intel**, choose Intel.
   - **Windows:** pick the Windows version.
2. Install it:
   - **Mac:** open the downloaded `Docker.dmg` and drag the Docker whale into **Applications**.
     Then open **Docker** from your Applications folder.
   - **Windows:** run the downloaded installer and keep the recommended settings. If it asks you to
     restart, restart, then open **Docker Desktop** from the Start menu.
3. Accept the terms when asked. **You don't need a Docker account**: if it asks you to sign in,
   choose **Skip** or **Continue without signing in**.
4. Wait until Docker Desktop says **Engine running** (bottom-left corner, with a green dot).
   Leave Docker Desktop open.

---

## Part 3: Start the Resume Tool (about 5 minutes, once)

You'll paste one line into a text window called the Terminal (Mac) or PowerShell (Windows).

1. Open the window:
   - **Mac:** press **⌘ Command + Space**, type `Terminal`, press **Return**.
   - **Windows:** click **Start**, type `PowerShell`, press **Enter**.
2. Copy this whole line (use the copy button at the top-right of the box):

   ```
   docker run -d --name jams-resume-tool -p 7860:7860 -v jams-resumes:/data -e ANTHROPIC_API_KEY=PASTE-YOUR-KEY-HERE ghcr.io/jdsmithwes/jams-resume-tool
   ```

3. Paste it into the window (**⌘ Command + V** on Mac, **Ctrl + V** or right-click on Windows).
   **Don't press Enter yet.**
4. Replace `PASTE-YOUR-KEY-HERE` with your key from Part 1:
   - Use the **left arrow** key to move back to `PASTE-YOUR-KEY-HERE` (it's near the end of the line).
   - Delete those words and paste your key in their place. There must be **no spaces** around the `=`.
   - The line should now contain `ANTHROPIC_API_KEY=sk-ant-…` followed by a space and `ghcr.io/…`.
5. Press **Enter** (Return on Mac).
6. The first time, it downloads the app (about 600 MB), which takes a few minutes depending on your
   internet speed. You'll see lines saying `Pulling` and `Downloading`.
7. It's ready when it finishes with a single long line of letters and numbers, like
   `4f8c2e…`. That's the ID of your running copy. You can close the window.

---

## Part 4: Use it

1. Open your web browser (Chrome, Safari, Edge or Firefox) and go to:
   **[http://localhost:7860](http://localhost:7860)**
   (`localhost` means "this computer". The app only runs on your machine.)
2. You'll see the welcome screen. Pick **Computer** (or **Cell phone** if you're on a small screen).

   ![The welcome screen asks whether you're on a cell phone or computer](images/1-welcome.jpg)

3. Follow the numbered tabs: **1 · Your background**, then **2 · Target job**, then **3 · Generate resume**.
   Each tab has a blue box at the top explaining what to put there.

   ![Tab 1: type, record or upload your work history](images/2-your-background.jpg)

4. On tab 3, click **Generate resume**. In about a minute you'll get your resume, a keyword match
   score for the job, and Word and PDF files to download.

   ![A finished resume with the ATS keyword match score and Word/PDF downloads](images/3-finished-resume.jpg)

5. Click **💾 Save** to keep it. Your saved resumes are on the **📁 My resumes** tab, and they stay
   on your computer even after you stop the app.

---

## Next time: start and stop it

You don't need the Terminal again.

- **Start:** open **Docker Desktop** → click **Containers** on the left → find **jams-resume-tool**
  → click the **▶ Start** button. Then go to [http://localhost:7860](http://localhost:7860).
- **Stop:** in the same place, click the **■ Stop** button. (Quitting Docker Desktop also stops it.)

Your saved resumes are kept either way.

---

## Get the newest version (optional)

When the app gets new features, open the Terminal / PowerShell and paste these one at a time,
pressing Enter after each:

```
docker pull ghcr.io/jdsmithwes/jams-resume-tool
```
```
docker rm -f jams-resume-tool
```

Then run the long line from **Part 3** again, with your key. Your saved resumes are kept: they live
in a separate storage area named `jams-resumes`, which this doesn't touch.

---

## If something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| `docker: command not found` or `'docker' is not recognized` | Docker Desktop isn't installed or isn't open | Open Docker Desktop, wait for **Engine running**, then try again (you may need to close and reopen the Terminal / PowerShell window) |
| `Cannot connect to the Docker daemon` | Docker Desktop is still starting | Wait for **Engine running**, then try again |
| `The container name "/jams-resume-tool" is already in use` | You already set it up | Nothing is wrong. Start it from Docker Desktop (see **Next time**) |
| `port is already allocated` | It's already running (or another program uses port 7860) | Just open [http://localhost:7860](http://localhost:7860) |
| The page won't load | The app is still starting | Wait 30 seconds and refresh. Check it shows as running in Docker Desktop → Containers |
| An error when you click **Generate**, mentioning the key or authentication | The key was pasted wrong, deleted, or has no credit | Check your credit and limit in the Anthropic console. To change the key, run `docker rm -f jams-resume-tool` and then the Part 3 line again with the correct key |
| An error about the spending limit | You reached the monthly cap you set | Raise the limit in the Anthropic console, or wait until next month |

Still stuck? Open an issue on the [GitHub page](https://github.com/jdsmithwes/resume_assistant/issues)
and describe what you see (never include your key).

---

## Remove it completely

Paste these into the Terminal / PowerShell one at a time. **The last one deletes your saved resumes**,
so download anything you want to keep first (📁 My resumes → **⬇️ Download all my resumes**).

```
docker rm -f jams-resume-tool
```
```
docker rmi ghcr.io/jdsmithwes/jams-resume-tool
```
```
docker volume rm jams-resumes
```

Then delete your key in the Anthropic console under **API keys**, and uninstall Docker Desktop if you
no longer need it.
