# SceneTell for NVDA

An NVDA add-on that brings SceneTell into the screen reader: describe videos from File Explorer, hear when jobs
finish, download their files, and describe images. `readme.md` is the user guide, and it ships inside the add-on as
its help page.

**The release holds image descriptions back.** Their code ships, and nothing leads to it. Everything below about
images is true of a build with them. See "Features held back", which also says where the guide is written.

SceneTell does the work, and the add-on is one more way to it. It adds no rules of its own: a price, a limit, or
what a plan allows is always SceneTell's answer, and never worked out here. Its words for settings, for files and
for what happens to a job are those of SceneTell's website, so a person who uses both is told the same thing in
both.

**Anyone can read this repository.** Before you write a comment, a note or a commit message, read "What belongs
here".

## Rules

These come from what NVDA users complain about in popular add-ons, and from NV Access's own guidance. Each is cheap
to keep and expensive to win back.

1. **Never block NVDA's main thread.** NVDA's watchdog treats half a second as a freeze. Anything that waits on
   Explorer, the disk or the network runs on a background thread (`app.background`). It comes back with
   `wx.CallAfter` to open a window, or through `feedback.speak` and `feedback.play` to speak or chime. The global
   plugin has no `event_*` handlers, so it costs nothing per focus change or keystroke. `GlobalPlugin.getScript`
   runs on every key, so it must stay cheap.
2. **Never steal focus or nag.** No window opens unless the user asked for it. A command must never fire twice
   by accident: one press of a describe command sends the image at once, and a second quick press sends nothing.
   It opens the conversation about that image instead. The description window takes the focus, and NVDA+Alt+D
   works only in Explorer, so after a key press the window waits out NVDA's double-press time before it opens,
   or the second press would never be heard. From the menu it opens at once. Failures of background work are
   logged and never spoken. Only a check the user asked for reports one.
3. **Secure screens: nothing at all.** `__init__.py` swaps in an empty plugin when `globalVars.appArgs.secure` is
   set. NVDA keeps a plugin's scripts active there even when its `__init__` returns early.
4. **Tokens live in Windows Credential Manager** (`core/credstore.py`), never in NVDA's config. NVDA copies nvda.ini
   to the system profile when a user chooses to use their settings on the sign-in screen.
5. **Script names are an interface.** NVDA stores users' own gestures by script name. Never rename a `script_*`.
6. **Take few keys.** Two defaults only, both one-handed with Caps Lock as the NVDA key. NVDA+Alt+D does what
   suits the selection, applies only in Explorer and on the desktop (`plugin.EXPLORER_GESTURES`), and is the only
   key most people need. NVDA+Alt+A shows the SceneTell menu, whose item letters work like a layer. Every other
   command is unassigned in Input Gestures. NVDA itself keeps taking keys: 2026.3 took NVDA+Alt+J, K and L.
7. **Standard library only.** NVDA bundles no HTTP library, and its bundled packages can change under us. No
   compiled modules, which tie an add-on to one Python build, and no executables, which antivirus scans flag.
8. **Always send our User-Agent** (`transport.setUserAgent`). It names the add-on and its version, and SceneTell goes
   by it (see "A version SceneTell no longer serves"). Never let a request go out with Python's default.
9. **Words.** Every string the user hears is in `_()` with a `# Translators:` comment. Use the website's names for
   settings and files. SceneTell *describes* videos and images alike, as the website's "Upload and describe" does:
   never "narrate". Write short, plain sentences that a screen reader reads well.
10. **`speakOnDemand=True`** on scripts that report something, such as describe, check now and uploads. Leave it off
    the ones that open windows.
11. **No updater of our own.** The NVDA Add-on Store updates add-ons, with stable, beta and dev channels. Self-update
    code is what drew "do not steal my focus" complaints against other add-ons.
12. **Every January, NVDA breaks the add-on API.** Test against the year's .1 beta and raise
    `lastTestedNVDAVersion` in `buildVars.py`, on the beta channel first.
13. **Say each thing once, and when it can be heard.** A window that opens cuts off what NVDA is saying. NVDA then
    reads every read-only field of one line in it, and after that the focused field, of which only the first line if
    it has several. So what there is to say of an image goes through `App._tell`, which waits for its window and then
    cuts in, and a read-only field has several lines, unless it is to be read as the window opens.

## What belongs here

This repository is about the add-on, and anyone can read it: its files, its history and every commit message. Write
for a stranger who wants to understand the add-on. Be friendly and plain, and explain freely what it does and why.

Of SceneTell itself, say what the add-on sends and what it expects back, which is in its code, and what the website
says in public. "SceneTell refuses it, so the add-on says why" is enough. How SceneTell works behind that is not this
repository's to describe.

That goes for everything that is committed: comments, docstrings, these notes, the guide, tests, CI files, and
commit messages, which can't be taken back once pushed. `tests/unit/test_source.py` catches two easy slips.

## Menus and access keys

The SceneTell menu has seven items: New job, Jobs and downloads, Videos, Images, Status, Account and Help. A build
without images has the other six, with their letters. A new command goes into the submenu for its kind of thing, not
onto the top. The letters work as keys after NVDA+Alt+A, so a changed letter changes what people press.
`tests/unit/test_menu.py` has the whole menu.

Access keys follow these rules, in this order:

1. A label's access key is the first letter of its first word.
2. A key is there once in a window, and once in a menu or submenu. Windows gives its own Close and Cancel buttons no
   key, because Escape is theirs. NVDA's settings window has C, for Categories, and A, for Apply, around every panel.
3. When two labels clash, the one used more keeps its first letter. The other takes the first letter of the word that
   tells it apart, and only then some other letter.
4. The same command has the same key everywhere: Ask is A, Copy is C, Delete is D, Filter is L, Refresh is R. That
   holds for a key that a clash gave it too. Describe again is G in its question as in the description window, where
   the description has D. Sign out is O wherever it is.
5. A context menu has its buttons' own labels and keys, and offers what they offer.

A button with nothing to act on is disabled. NVDA says "unavailable" on it and Tab skips it, and that is right: no
enabled button whose only answer is a sentence about why not. Windows drops the focus of a control that is disabled,
so move the focus first (`ui.imageDescription.enable`).

`tests/unit/test_accessKeys.py` reads the windows' labels from the source, and checks rules 2 and 4. Add a new window
to its list. The load test checks the real controls (`_checkKeys`, `_checkMenu`).

## Layout

```
addon/globalPlugins/sceneTell/
  __init__.py      secure-screen guard
  features.py      what this build offers: image descriptions or not
  plugin.py        GlobalPlugin: scripts, the SceneTell menu, the settings panel
  app.py           the App: what each command does, and the threads
  settings.py      NVDA config section and the settings panel
  watcher.py       background check for finished jobs
  explorer.py      Explorer's selection and video lengths, via Shell COM
  screen.py        screen capture with GDI, for describing the screen or an object
  clipboard.py     images and copied files from the clipboard
  feedback.py      speech, sounds, errors in words
  ui/              the windows: sign-in, the quick window and the New job form, the organization's defaults
                   for new jobs, Jobs and downloads with a job's details and its revision, a coupon, and for
                   images the description, the questions and the image history. jobWords.py has what is said
                   and shown about a job, in the web's words
  core/            no NVDA imports, unit tested
    transport.py   HTTP, uploads and downloads in 1 MiB steps, and a disk's refusal apart from the network's
    oauth.py       device flow, refresh, revoke
    client.py      the requests to SceneTell
    credstore.py   Windows Credential Manager
    jobstate.py    what changed between two looks at the jobs, and what a job's runs allow: starting, revising
    submit.py      prepare and upload, and starting the job at the price that was shown
    tracks.py      a video's audio and caption tracks, read from the header of an MP4 or Matroska file
    media.py       file types, the files of a job and of each of its runs, and download names
    describing.py  an image on its way to its description, a press's images and which window opens on them,
                   and a question about an image of any age
    history.py     the image history: what is saved about each image, and deleting it
    sqlite.py      the SQLite that comes with Windows, through ctypes, since NVDA ships no sqlite3
    picture.py     the JPEG copies that are sent to be described, made by Windows' image code (WIC) through ctypes
    png.py         PNG encoding, and clipboard bitmaps made into PNGs
  sounds/          finished, uploaded and failed, made by tools/makeSounds.py
```

## Features held back

`features.py` says what a build offers, with one line for each feature: `IMAGES = False`. It is a fact about the
build. There is no setting for it, and nothing changes it while NVDA runs.

A feature that is held back keeps all its code, which is tested as ever, and loses every way to it. For images:

- **The menu** has no Images submenu (`plugin._fillMenu`).
- **Input Gestures** lists none of the six image commands. They are made inside `if features.IMAGES:` in the
  plugin's class, under their own names (rule 5), so a key given to one of them in a build with images keeps
  working. The two commands whose descriptions speak of images have one for each kind of build.
- **NVDA+Alt+D** describes videos only (`App.describeSelection`, `_route` and `_askWhat`). An image is "not a video
  SceneTell can describe", the Open dialog asks for videos, and a second quick press does nothing, so nothing waits
  for one either.
- **The settings panel** has no "Image descriptions" group, and saving leaves the image settings as they were.
- **Copy support info** says "Image descriptions: not in this build", and leaves the image settings out.
- **The user guide and the changelog** have no word of it. See below.

Offer the feature at these places only. Do not test `features.IMAGES` further in, where the work is done: the code
behind is the same in every build, and that is what keeps it working while it waits.

One thing stays, on purpose: signing out still asks about an image history that has entries. Only a build with images
makes one, and it is the person's to delete.

**The guide and the changelog are written from `docs/`.** `docs/readme.md` and `docs/changelog.md` say everything,
with marks around what belongs to a feature, and around what to say instead:

```
<!-- images -->
Only in a build with images.
<!-- end -->
<!-- no images -->
Only in a build without them.
<!-- end -->
```

`uv run python tools/makeGuide.py` writes `readme.md` and `changelog.md` from them for what `features.py` says.
Change the files in `docs/`, never the written ones, and run it. A mark is a line of its own, and blocks do not
nest. `tests/unit/test_features.py` fails when the written files are out of date, and when a build without images
has a word of them in either.

**To turn images on,** in one commit:

1. `features.py`: `IMAGES = True`. Then `uv run python tools/makeGuide.py`.
2. `buildVars.py`: `addon_description`, which says images are coming soon, and `addon_changelog`. The Add-on Store
   shows both, and the template keeps them out of the marks' reach.
3. `.github/workflows/build_addon.yml`: take out the step "Load it again as a build with images".

Until then CI loads both builds in NVDA (`tests/nvda/loadInNvda.py`, which reads the build's `features.py` for what
to expect), and the unit tests cover both: `test_menu.py` imports the plugin twice, `test_app.py` runs with images
and has `WithoutImagesTests`, and `test_features.py` has the settings panel.

A test build with images is the same three commands as that CI step: change the line, run `makeGuide.py`, and build.
Do it in a throwaway copy, never in a commit.

## The image history

`core/history.py` keeps every described image in `%LOCALAPPDATA%\SceneTell\NVDA image history`, until the person
deletes it.

- **A portable copy of NVDA keeps it in its configuration folder,** `userConfig\sceneTell\imageHistory`
  (`app.historyFolder`). That is where NVDA keeps everything that is the person's in a portable copy: add-ons,
  profiles, dictionaries, and its own Remote Access data. So the history goes where the copy goes, and nothing stays
  on a PC the copy was used on. An installed copy keeps it out of the configuration folder, because NVDA copies that
  whole folder to the sign-in screen's profile, where other users of the PC can read it. Keep any new file that is the
  person's in one of these two places, and nowhere of our own making.
- **An installed copy takes in a history that came with a copied configuration** (`App._takeIn`, `history.takeIn`).
  Installing NVDA from a portable copy can copy that copy's configuration, and the histories in it land where an
  installed copy keeps none. So it adds them to its own, account by account, when it starts and before the history
  is first used. An image that both have stays as the installed copy had it. Then it deletes them where they came
  to, as Delete history does. A file it can't read, or one from a newer version of the add-on, stays where it is and
  is logged.
- **It belongs to the account.** Each account has a file of its own, named by the account's id, which comes with the
  sign-in (`Client.account`). `App._histories` is the one way to it. Signing out, or signing in as someone else,
  closes the windows that show the last account's images.
- **Never save a picture,** only where its file was and its SHA-256. A picture that isn't a file can't be given back
  to SceneTell, and the add-on says so.
- **An image that is in it is never paid for twice.** The newest entry with the same SHA-256, adult setting, language
  and length answers, with no request (`History.find`). Only Describe again makes a new one. It sends a token of its
  own (`again`), and the new description is another entry. The entry keeps the token, because giving the image back
  needs it too.
- **It must never stop a description.** A file that can't be used is logged once, and memory stands in for it. The
  add-on never deletes or repairs such a file by itself: only Delete history, in the history's window, and the
  settings' button do.
- **Deleted means gone.** SQLite overwrites what is deleted (`secure_delete`), and deleting everything removes the
  file. `App._deleteHistory` is the one place for that.
- **Only the person deletes it.** Signing out asks whether to, and keeping is the default button. A sign-in that
  SceneTell ended, or another server in settings, asks nothing and deletes nothing.
- **Two copies of NVDA can have it open,** so keep nothing from it in memory that another copy could change.
- **SQLite comes with Windows,** in whatever version that Windows has (`winsqlite3.dll`, a documented part of
  Windows since Windows 10). Use nothing that SQLite 3.8.5 lacks. It is from 2014 and older than Windows 10, and CI
  runs the unit tests on it as well as on the newest (`tests/oldSqlite.py`). Without Windows' SQLite there is no
  history, and everything else works.
- To save more, add a step to `_STEPS`. Never change a step that has been released.
- With saving off, nothing is written, and turning it off deletes nothing.

## The Jobs and downloads window

`ui/jobsDialog.py` answers in speech what the person does there, because nothing else tells them. Its name is the
menu item's: "Jobs and downloads".

- **Narrowing the list says how many jobs it shows,** in the words and at the pace of the job list on SceneTell's
  website: "3 of 12 jobs shown.", "All 12 jobs shown." and "No job names
  contain “x”.", once the field has been still for 200 ms. A count that comes out the same is not said again, and
  it is never said over a key's echo. `ui.Settled` does this for any window with a filter. A list that changes by
  itself, as when a job finishes, says nothing.
- **Refresh says what changed** (`jobsDialog.refreshText`): the job and its new state, or how many jobs when there are
  several. When nothing changed it says so, and the count. The focus, the selection and the checked files stay.
- **No file is ever checked for the person.** The Files list starts with nothing checked, for every job and every
  run, and what the person checked stays while the list is of the same job and run. The settings' files are for
  automatic downloads only.
- **The Download button's label says how many files it will download.** A new label is never spoken. With no file
  checked that the plan includes, the button is disabled.
- **Enter never scolds and never does nothing** (`JobsDialog._mainAction`). It downloads the checked files. With
  none checked it goes from a finished job to its files, and downloads the file it is on in the Files list. It
  starts a job that can be started. Of any other job it says how it stands and why, and of an upload how far it is.
- **Why is said in the website's words** (`ui/jobWords.py`): why a run failed, why an upload was refused, what was
  degraded, and what a wait for credits needs. Its sentences are the website's, so change one only when the website
  changes. The add-on's own words are the states, and the few sentences about its own windows. A code that the
  add-on does not know gets one general sentence, never the code. The job list does not say why, so the reason is
  read from the job itself: by Enter, in Details, and when the watcher finds that a job ended
  (`App._withReasons`), where a failed read costs only the reason.
- **What a job allows comes from its runs,** as on the website's job page (`core/jobstate.py`): a revision whenever
  no run is in flight and a finished description is there, a start whenever every run was withdrawn. The job's own
  state says neither. The window reads each selected job's runs, and keeps the last ones it read while it reads
  again, so the buttons do not flicker.
- **"Files from" is built by hand,** a label and a choice in a sizer. NVDA's `LabeledControlHelper` loses the label's
  access key when the pair is hidden and shown again. It is shown only for a job with files from two or more runs.
  An earlier run's download has the run in its name (`App._save`), and the newest run's has the name it always had.
- **A download that is on its way is not started again** (`App._downloading`), and a disk's refusal is said as what
  it is (`transport.DiskError`, `app.saveErrorText`), never as a lost connection.
- **The revision window says what a revision uses before anything is written** (`ui/revision.py`), in a text that
  NVDA reads as the window opens, so nothing is spoken for it (rule 13). Without a plan, or with only descriptions
  too old to revise, it has no field to write in. A plan that can't be read counts as one, because SceneTell refuses
  by itself.
- **Details is one read-only field of several lines** (`ui/jobDetails.py`, text from `jobWords.detailsText`): a
  heading on a line of its own, then lines of "Name: value", the newest run first.
- **The context menu is made from the buttons** (`JobsDialog._commands`), so its names and access keys are theirs.
- **Several files go into a folder named after the job** (`media.jobFolder`), and one file goes straight into the
  download folder. A finished job downloaded automatically follows the same rule. The folder is the same every time:
  the job downloaded again, or another job of the same name, adds to it, and a name that is taken gets a number
  (`media.uniquePath`). Nothing is ever overwritten. What is said when the files are saved names the folder.

## The account

The add-on says what an account has and does two small things with it. Buying credits, plans, invoices and the
transaction history stay on the website, which Open SceneTell's website opens.

- **Status** ends with the account (`Client.billing`, which gives SceneTell's answer as it comes): the balance, the
  revisions and when they expire, and the plan with the day it renews or ends. `app.accountSentences` has the
  sentences of the website's Billing page, one for each thing, and says nothing of what an account doesn't have. A
  locked organization hears so first, in the website's sentence for a refused start. When that page's words change,
  change them here.
- **A coupon** is redeemed in `ui/coupon.py`, with the page's sentences for what it gave (`app.couponText`) and for
  each refusal (`feedback.couponErrorText`). The request is never sent twice by itself. The window closes on a coupon
  that was redeemed, and a window that closes cuts off what NVDA is saying, as one that opens does. So
  `App.closeAndSay` waits for NVDA to have left the window.
- **The referral link** is built here (`Client.referralUrl`), for the server the add-on is signed in to.
- **What's new** shows SceneTell's news (`Client.announcements`) in NVDA's own window for reading, which cleans the
  HTML first (`app.newsHtml`). It is fetched only when the person asks. Never check for a new post in the
  background, and never mention one.
- **Dates that are heard** are written out by Windows, as NVDA's own date command has them (`feedback.date`). The jobs
  list keeps the short form.

## Describing videos

The menu's New job opens the form whether or not a video is selected, and its Browse button chooses videos. Describe
video, in the Videos submenu, and NVDA+Alt+D on a video are the quick way, for the selected videos.

- **No command tells a person to select something first.** With nothing selected, it asks with the standard Open
  dialog: Describe video for videos, and NVDA+Alt+D for a video or an image (`App._choose`), and then does with the
  chosen file what it does with a selected one. After a key press that dialog waits out NVDA's double-press time, as
  the description window does, and a press while it is open or about to open asks nothing more.
- **The quick way shows the form until the person says it need not** (`submitDialogs.show`), so that everyone meets
  the settings once. That form starts with a sentence that says why it is there, and has "Do not show this form
  again". The checkbox is the `newJobForm` setting, saved at once, as the description window's is. From then on the
  quick way opens the short window, whose Customize opens the form. The form that New job or Customize opens has
  neither the sentence nor the checkbox. The settings panel turns the form back on.
- **The organization's defaults have a window of their own** (`ui/jobDefaults.py`), which a button in the settings
  panel opens: the website's page for them, in its words. It is made of the form's own controls
  (`ui/jobSettings.py`), so each setting is built once. Save sends only what changed, and clears a setting that was
  put back to SceneTell's own default. Someone who may not change the defaults reads them there.
- **One gathering, then a window.** `submit.prepare` asks everything a window shows, at once, and the window is made
  with all of it, so NVDA reads it whole as it opens. `submit.choose` asks again only what depends on the videos, for
  the form's Browse. The form then speaks what it shows of them (`FormDialog.heard`), because NVDA reads a window's
  sentences only as it opens, or comes back to the front.
- **Uploading is consent to a price that was shown** (`submit.consents`): the video's price, or the price of a
  second for a video whose length Windows can't read. Without either, the upload starts nothing.
- **The add-on works out no price and no limit.** The price of a second is an hour's price divided out, as the
  website shows it, and the least price is the price of no length at all. Both are quotes.
- **A setting that takes a plan** is offered when SceneTell says the organization may use it (`submit.allowed`), as
  on the website. A locked organization is told before any window opens.
- **A video's tracks are read here** (`core/tracks.py`), from the file's own header, because an add-on can ship no
  compiled code. A track's number must be the one FFmpeg gives it, so the reader says nothing of a file it is not
  sure of, and the form then offers what the website offers for a file it can't read. Check any change to it
  against ffprobe on real files. It never opens a file that is only in the cloud.
- **A sentence NVDA would read at every opening is left out** when it is true of most videos: the track group is
  there only with a choice in it, or with something unusual to tell.
- **A video from a link is described on the website.** The add-on can't fetch one. New job from a link, in the
  Videos submenu, opens the website's New job page (`plugin.NEW_JOB_PAGE`), and the job then shows in Jobs and
  downloads like any other.
- **Access keys** follow "Menus and access keys" above. Browse is B wherever it is.

## Development

```
uv sync                                          # build, lint and type-check tools
uv run ruff check .
uv run ruff format addon tests tools             # the template's own files stay as upstream has them
uv run python -m unittest discover -s tests -v   # plain Python, with stand-ins for NVDA in test_app.py
uv run python tools/makeGuide.py                 # writes readme.md and changelog.md from docs/, after a change there
uv run python tests/oldSqlite.py                 # the unit tests on SQLite 3.8.5, which it downloads. CI runs it
uv run pyright                                   # needs NVDA's source at ../nvda/source
uv run scons                                     # builds sceneTell-<version>.nvda-addon
```

CI also loads the built add-on in NVDA's real startup sequence (`tests/nvda/loadInNvda.py`): NVDA's source at the
release tag, the compiled parts of the same release unpacked from its installer with 7-Zip, and NVDA's runtime
packages at its own pins (`tests/nvda/requirements.py`). It fails on any exception or logged error while NVDA loads
the add-on and the add-on builds its menus, settings panel and windows. The `load-in-nvda` job in
`.github/workflows/build_addon.yml` has the exact steps for running it locally; give it a throwaway NVDA checkout,
because it adds files to it.

For pyright, clone NVDA's source beside this repository at the release you target:
`git clone --depth 1 --filter=blob:none --sparse --branch release-2026.3.1 https://github.com/nvaccess/nvda ../nvda`
then run `git sparse-checkout set source` in it.

To try a build, press Enter on the `.nvda-addon` file and NVDA offers to install it. NVDA then restarts. Never
launch a second NVDA to test, because starting NVDA replaces the copy that is running.

Commits go on branches. `prek install` adds the hooks, which include ruff and pyright, and refuse commits to main.

## Releasing

Before a release, look at `features.py`: it is what the release offers. Tag `vX.Y.Z` on main, or `vX.Y.Z-beta` for
the beta channel. CI builds the add-on, attaches it to a GitHub release
with its SHA-256, and marks hyphenated tags as prereleases. Then submit it to the Add-on Store through
`nvaccess/addon-datastore`. The first submission is reviewed by hand. The store needs the source and the download to
be public, and it expects a GPL v2 compatible licence.

## A version SceneTell no longer serves

SceneTell can stop serving a version of the add-on that gets something wrong. The add-on gives its version with
every request, in its User-Agent (rule 8), and a version that is no longer served is refused (`client.OUTDATED_CODE`).

- **The add-on asks nothing.** There is no version check here, no timer and no request for one. The refusal is the
  whole mechanism, so it reaches a copy of any age at its next request.
- **`Client._withAuth` makes the refusal an `Outdated`,** which is not an `HttpError`. Much of the add-on goes on
  without an answer: a price that can't be asked is no price. None of it goes on without this one, so a command
  ends at its first request, and `feedback.errorText` says `feedback.updateText`.
- **These still work:** the settings, the guide, Copy support info, the image history, the website and signing out.
- **The watcher treats it as any failed check.** Nothing is said, and it asks less and less often, down to once in
  half an hour. Only a check the person asked for says the sentence.
- The sentence names the Add-on Store, which is the one way the add-on is updated (rule 11).

## Signing in

The add-on signs in as `scenetell-nvda` (`core/oauth.py`, `CLIENT_ID`), which the page where the person approves the
sign-in shows. It never sees a password. A saved sign-in keeps that name with it, because renewing it and ending it
must send it.

## How an image is described

A press sends for one description, of the length the settings choose: short, one paragraph, or long, everything in the
image. Each has its own price, id and place in the history. Every part of this is there to have it heard sooner.
Measure before changing it.

- **A copy goes up, not the file** (`Client.describeImage`). A short description is made from a copy of 1 megapixel, and
  a long one from at most 8, because small print needs that many.
- **A short one is waited for,** as a question is. It takes about three seconds.
- **No connection is held while a long one is written,** and nothing is ever streamed. Its request is answered at
  once, and then quick checks ask whether the description is in (`Client._whenDescribed`). They start only after
  that first answer.
- **Windows makes the copies** (`core/picture.py`), in a fraction of the time that uploading the file would take. It
  raises `NoCopy` for anything it might show differently, such as a see-through image. Such an image goes up as it is and
  is waited for, because only then can SceneTell say what is wrong with it.
- **The SHA-256 of the image's own file goes up with the copy** (`source`). So the same image, described with the
  same choices, is the same image to SceneTell however its copy comes out, and the file itself can be given back
  later.
- The connection is opened at the key press (`Client.getReady`), while the image is still found and read.
- A picture of the screen, or a bitmap from the clipboard, becomes the large copy straight away and is the image.
- Each answer has a `title` of a few words. It is for the history's list, and is never spoken as a description.
- **SceneTell can refuse to describe images at all,** and the add-on then says so in a sentence. It never asks
  beforehand, which would slow every press.

A question sends only its words, because SceneTell has the image and its conversation for an hour after its last
use. After that the add-on gives the image and its conversation back, for free (`Client.restoreImage`), and then
asks. Only if SceneTell won't take them does it describe the image again, and it asks the person first, because that
is paid for (`describing.ask`).

The add-on sends at most five images at once, and four for one press (`describing.AT_ONCE`), so one image never
waits behind a folder. When SceneTell answers that it is busy, the image is sent again a few times. Answers come in
any order, and `Batch.say` puts what is spoken in the order of the list, each with its image's name.

## Requests

Every request names the organization it acts for, and one place adds it: `Client.callWithHeaders`.
`Client.organization` asks for the person's organizations once in each sign-in, and takes the first, their default,
as the website does. Its id is saved with the sign-in, so a restart of NVDA doesn't ask again.

`Client.jobs` reads the job list a page at a time. It keeps each page's ETag and sends it back in `If-None-Match`,
so a page that has not changed comes back as a 304 with no body.

Every request asks for gzip (`transport.requestWithHeaders`), which makes an answer about a tenth of the size.
http.client neither asks for it nor unzips it by itself.

A connection stays open for the next request for `transport.IDLE_S` after its last one, and no longer: never hold one
open to wait for something. Only a request that may safely reach SceneTell twice goes out on a connection that was
open already (a GET, or one sent with `resend`), because the server may close that one at the same moment, and then
the request is sent again on another. `transport.openAhead` opens one while a picture is still being read.

Wi-Fi can drop without closing a connection, and then nothing tells a program that waits for an answer. So API
requests open their connection within a few seconds or fail, and have Windows check on the other end while they wait
(`transport._watch`). A lost connection ends the wait in about ten seconds, and a server that is only slow keeps its
whole timeout. An image or a question is then sent again (`Client._untilAnswered`), and so is the request that makes
a job of an upload (`submit._makeJob`). Those are safe to repeat, and nothing else is: sent twice, they are still
paid for once, and make one job. Never send anything else again by itself.
