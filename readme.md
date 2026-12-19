<!-- Written by tools/makeGuide.py from docs/readme.md. Change that file, not this one. -->

# SceneTell for NVDA

SceneTell writes and voices audio description for your videos. This add-on brings it into NVDA: select a video in
File Explorer, press NVDA+Alt+D, and NVDA tells you when the described version is ready to download.

One key does it all: NVDA+Alt+D describes the videos that are selected. NVDA+Alt+A opens the SceneTell menu for
everything else.

## Getting started

1. Press NVDA+Alt+D on any video in File Explorer. Or press NVDA+Alt+A, then A for Account, then I for Sign in.
2. A window shows a short code. Press Enter to open SceneTell in your browser, and sign in if it asks.
3. Check that the browser shows the same code, then choose Approve.

The window closes by itself and NVDA says "Signed in to SceneTell." The add-on never sees your password. You stay
signed in on this computer until you sign out, or until you change your SceneTell password.

## Describing videos

In File Explorer, select one or more videos and press NVDA+Alt+D. With nothing selected, the key opens a standard
Open dialog, where you choose the videos.

At first the New job form opens, which has every setting of a job and is described below. Its first sentence says
why it is there. Near its end is a checkbox, "Do not show this form again". Check it, and from then on a short
window opens instead. It tells you which voice and settings will be used, what it costs, and your balance. Press
Enter, on Upload and describe, to start.

- The short window's settings are your organization's defaults, the ones on SceneTell's settings page. Change them
  there, or with Defaults for new jobs in the add-on's settings, and every video you describe this way uses them.
- Choose Customize for the New job form on the same videos.
- To have the form open every time again, check "Show the New job form when I describe a video" in the add-on's
  settings.
- Adult content is chosen video by video, and always starts unchecked.
- If your balance is short, the window has a Buy credits button that opens SceneTell's billing page. A video sent
  anyway waits, and starts by itself once you've bought credits.
- If a job of yours that isn't finished may be of the same video, the window names it, and you check "Upload this
  video anyway" before you can upload. SceneTell goes by the file's size, so it can be wrong.

NVDA+Alt+A, then V for Videos, then D for Describe video, does the same. With no video selected, or away from File
Explorer, it opens a standard Open dialog to choose the videos.

To hear what videos would cost without uploading them, press NVDA+Alt+A, then V for Videos, then P for Price check.
It prices the selected videos, or asks which ones.

To describe a video from a link, such as one on YouTube, press NVDA+Alt+A, then V for Videos, then N. It opens
SceneTell's New job page in your browser, because a link is read there and not by the add-on. The job then shows in
Jobs and downloads like any other.

NVDA says when the upload starts and at each quarter, and once it is done, with a short sound when it finishes and
another if it fails. You can keep working the whole time.

### The New job form

Press NVDA+Alt+A then N for the New job form, as on SceneTell's website. You need not select anything first. It
opens on the videos selected in File Explorer, or with no video, and Browse chooses videos from a standard Open
dialog. Once a video is chosen, NVDA says its length and what it costs. Until then, Upload is unavailable.

- Video file shows the chosen video and its length, or the names of several.
- Job name is the file's name unless you type another. Several videos are each named after their file.
- The video is described in the language you choose, and Voice lists only that language's voices. Choose All
  languages, at the end of the list, to hear every voice, each with its language. Play sample plays a short passage
  in the chosen voice, and the same button stops it.
- Describe adult content explicitly is chosen video by video, and always starts unchecked.
- Description instructions, Describing over speech and Audio download format are as on the website. Without a
  plan, instructions and MP3 are unavailable, and the form says so.
- Uncheck "Start describing as soon as the upload is checked" to upload now and start later, from Jobs and downloads.
  Nothing is charged until you start.
- Check "Save these choices as my organization's defaults" to make them the defaults for every video from now on,
  the same ones SceneTell's settings page edits. Only your organization's owners and admins can.

If Windows can't tell a video's length, the form says what a description costs for each second of video, and
SceneTell charges for the length it measures. Videos larger than SceneTell accepts are left out, and the form names
them.

### Audio track and closed captions (beta)

For one video, the New job form has this group when there is something to choose or to tell. A video with one audio
track and no closed captions has neither, so the group is left out.

- Audio track lists the video's audio tracks when it has more than one, each with its language and what else the
  file says of it. The job uses the one you choose.
- Reading closed captions aloud is Off unless you change it. Closed captions are text stored in the video file,
  which a player can turn on or off. This setting doesn't affect open captions, which are part of the picture.
- With Choose a track, Closed caption track lists the tracks, and SceneTell reads the captions in the one you
  choose, even over speech.
- Captions made for deaf and hard of hearing people say who is speaking and describe sounds, as in "[door slams]".
  SceneTell leaves these out unless you check "Also read speaker names and sounds".
- Closed captions that are stored as pictures can't be read aloud yet, and the form says so.

The add-on reads the tracks of MP4, MOV, M4V, 3GP, MKV and WebM files. For any other file, the job uses the first
audio track, and the choice for captions is Off or Let SceneTell decide. SceneTell then chooses after the upload: it
reads the captions when the speech is in a different language from the description, and otherwise only captions
made for signs and foreign speech, if the video has them.

## When a job finishes

While a job is in progress, the add-on checks SceneTell every minute. When it finishes, you hear a chime and the
job's name, such as "SceneTell: clip is ready." When nothing is in progress, it checks only every 15 minutes, so it
costs nothing you would notice.

NVDA also says why, in the words of SceneTell's website, when a job doesn't simply finish:

- If part of a finished video was described less well than usual, NVDA says which part, from when to when.
- If SceneTell couldn't describe a video, or couldn't use an upload, NVDA says the reason, such as "This file has
  no video. Please upload a video file." When something went wrong on SceneTell's side, it says that there is nothing
  you need to do.
- If a job waits for credits, NVDA says what it costs, what you have, and how many more credits you need.

Press NVDA+Alt+A then S, for Status, to hear what's happening right now: uploads, and jobs being checked or described
or waiting for credits. Then it says what your account has, in the words of SceneTell's Billing page: your balance,
how many revisions you have and when they expire, and your plan with the day it renews or ends. What you don't have is
left out, so without a plan you hear nothing about one.

Once per sign-in, when your balance would cover less than about ten minutes of video, NVDA mentions it after a job
finishes. It never repeats, and settings can turn it off.

Press NVDA+Alt+A then J to open Jobs and downloads. Choose a job and press Enter, or Alt+F, to go to its files.
Check the files you want with the space bar, and press Enter or choose Download. No file is checked for you. To
download one file without checking anything, press Enter on it. The Download button's name says how many files it
will download, such as "Download 2 files". Files are named the way SceneTell's website names them. One file is saved
straight into your Downloads folder. Several files are saved together in a folder there that is named after the job,
and NVDA says the folder's name when they are saved. The files are:

- Described video: the original picture and sound with the description mixed in.
- Audio-only version: the original sound with the description mixed in, without the picture.
- Description audio: the description on its own, for mixing into your own edit.
- Description script with timestamps: each description with its timestamp, in order.
- Description script without timestamps: the same descriptions as text alone.
- Enhanced transcript: everything said in the video with the description woven in, as text to read, for example on
  a braille display. If your plan doesn't include it and you are deafblind, write to support@scenetell.ai and
  SceneTell gives you access whatever your plan.

### The Jobs and downloads window

Each job in the list has its name, how it stands, and the date and time it was created, as Windows shows dates and
times for you.

- Type in "Filter by name", Alt+L, to narrow the list to jobs whose names contain what you type. Check "Show only
  ready jobs" to hide the rest. When you stop typing, NVDA says how many jobs are shown, such as "3 of 12 jobs
  shown."
- Enter does the selected job's main thing. On a finished job it downloads the files you checked, and with none
  checked it goes to the job's files. It starts a job that was uploaded without starting. On any other job it says
  how the job stands and why: why SceneTell couldn't describe it or couldn't use the upload, or what a job that waits
  for credits costs and how many more credits you need.
- "Files from", Alt+M, is there when a job has files from more than one run, such as an initial draft and a
  revision. The newest run is chosen. Arrow to another run, and the Files list has that run's files at once. An
  earlier run's files are saved with the run in their names, such as "clip described video, Initial draft.mp4".
- The Applications key, or Shift+F10, lists everything you can do with the selected job, under the same names and
  with the same access keys as the buttons.
- View the script shows a finished job's description script in a window, to review line by line without downloading
  anything. It shows the script of the run chosen in "Files from".
- Details, Alt+E, opens a window with everything SceneTell's website tells about the job, as text to read line by
  line: how its newest run went, with the reason if it failed and any warnings, then the original file, its
  duration and when it was created, the job's settings, and its earlier runs. Each revision has the instructions you
  gave and the report of what SceneTell did about each of them. Copy, Alt+C, copies all of it.
- Ask for a revision opens a window that says first what the revision uses, such as "This uses 1 of your 3
  revisions.", and when revisions expire. "How to use this tool" has the website's directions. Write what should
  change in "Revision instructions" and choose Send. You're asked once more, with the price, before anything is
  sent. If the job has several descriptions that can be revised, "Run to revise" chooses which, and the newest is
  chosen. Without a plan, the window says that revisions require a plan, and has a button that opens the plans on
  SceneTell's website. You can revise a finished description also after a later revision failed or was withdrawn.
- Open on the website opens the job's page. For a job that waits for credits it opens the job's credits page, where
  you can buy them.
- Start the description starts a job that was uploaded without starting, or whose wait for credits you cancelled.
  You hear the price and your balance first.
- Cancel credit wait withdraws a job that is waiting for you to buy credits. Nothing was charged, and you can start it
  again later.
- Open Downloads opens the folder that your files are saved in.
- Refresh loads your jobs again and says what changed, such as "intro: ready." or "1 new job." If nothing changed,
  it says so, and how many jobs are shown. Your place in the window and the files you checked stay as they were.

Buttons that don't apply to the selected job are disabled, so Tab skips them. Download is disabled while no file is
checked. Pressing Download again while files are on their way starts nothing new. If a file can't be saved, NVDA
says whether the disk is full or Windows refused the folder.

In settings you can have finished jobs downloaded automatically, choose which files those downloads take, and choose
another folder. That choice of files is for automatic downloads only: in the window, you check the files yourself.
Files downloaded automatically are saved the same way: one file straight into the folder, several in a folder named
after the job.

## Your account

The Account submenu of the SceneTell menu, NVDA+Alt+A then A, has two things from SceneTell's website besides signing
in and the settings:

- Redeem coupon, R: a window with one box for a coupon's code. Type or paste the code and press Enter, or choose
  Redeem, Alt+R. The window closes, and NVDA says what the coupon added to your balance. If SceneTell doesn't take the
  code, NVDA says why, and the code stays in its box for you to correct. Redeem is unavailable until a code is written,
  and Escape closes the window.
- Copy referral link, C: copies your own link for inviting people to SceneTell, and NVDA says "Link copied." When
  someone signs up with it and subscribes to a plan, SceneTell adds credits to your account and to theirs. Once your
  referrals have earned you credits, NVDA says how many after it copies the link.

Buying credits, choosing or changing a plan, invoices and your transaction history are on SceneTell's website. Open
SceneTell's website, W in the same submenu, takes you there.

To read SceneTell's news, press NVDA+Alt+A, then H for Help, then W for What's new. A window opens with every post,
newest first, to read as you read a web page. Each post is under a heading with the day and time it was published, so
H moves from post to post, and Enter on a link opens it in your browser. The add-on never mentions news by itself: it
looks only when you ask.

## Keys

The add-on takes two keys:

- NVDA+Alt+D describes the videos that are selected, and asks which videos to describe when none is. It works in File
  Explorer and on the desktop. Everywhere else the key is left alone, for NVDA and your other add-ons.
- NVDA+Alt+A opens the SceneTell menu, from anywhere. You can arrow through it, or press an item's letter straight
  after NVDA+Alt+A. A letter runs its item at once, or opens its submenu, where one more letter runs an item. So
  NVDA+Alt+A, then V, then P says what the selected videos would cost.

The menu, with each item's letter:

- N: New job, the full form
- J: Jobs and downloads
- V: Videos
    - D: Describe video, the selected videos or ones you choose
    - N: New job from a link, on the website
    - P: Price check, what the selected videos would cost
    - C: Check for finished jobs now
- S: Status, what's happening now
- A: Account
    - I or O: Sign in, or Sign out
    - S: Settings
    - R: Redeem coupon
    - C: Copy referral link
    - W: Open SceneTell's website
- H: Help
    - U: User guide, this guide
    - W: What's new, SceneTell's news
    - C: Copy support info, for a message to SceneTell's support

The same menu is in the NVDA menu, under Tools, SceneTell. Every command is also in NVDA's Input Gestures dialog, in
the SceneTell category, where you can give it a key of its own.

## Settings

Open NVDA's settings and choose SceneTell, or use NVDA+Alt+A, then A for Account, then S for Settings. You can turn
the check for finished jobs on or off, and change how often it checks while a job is in progress. You can also turn
the chime and the spoken message on or off, choose the download folder and the files that automatic downloads take,
turn upload progress and its sounds on or off, and turn the low balance mention on or off.

For new jobs, you can choose whether describing a video opens the New job form or the short window. Defaults for new
jobs opens your organization's defaults, the ones on SceneTell's settings page: the language and voice, description
instructions, describing over speech and the audio download format. Owners and admins change them there, and Save is
available once something is changed. To clear a default, set it back to SceneTell's own: no instructions, Automatic,
SceneTell's default voice, or M4A. Other members can read them. The button is available while you're signed in.

## When the add-on is out of date

SceneTell can stop serving an older version of the add-on, when that version would get something wrong. Then whatever
you ask of SceneTell says "This version of the SceneTell add-on is out of date and can't be used. Update it in the
Add-on Store, in NVDA's Tools menu." and does nothing else. Finished jobs are no longer announced or downloaded
either. Your jobs carry on at SceneTell meanwhile, and their files are there for you after the update.

To update, open the NVDA menu, then Tools, then Add-on store, and go to the Updatable add-ons tab.

These still work: the settings, this guide, Copy support info, Open SceneTell's website and signing out.

## Privacy and security

- Your sign-in is kept in Windows Credential Manager, encrypted, not in NVDA's settings files. You can see it there
  as "SceneTell NVDA add-on".
- On secure screens, such as the Windows sign-in screen and User Account Control prompts, the add-on does nothing at
  all.
- The add-on sends SceneTell only the files you choose, and it asks SceneTell only about your own jobs.

## Getting help

Write to support@scenetell.ai. It helps to paste in the add-on's support info: press NVDA+Alt+A, then H for Help, then
C for Copy support info, and it is copied to the clipboard. It has the add-on's, NVDA's and Windows's versions, the
SceneTell server, whether you're signed in, your SceneTell settings, the names of your other add-ons, and the add-on's
recent problems. It has no sign-in or account details, and nothing NVDA spoke or you typed. Read it over before you
send it, because a problem's details can name a file.

## For developers

See AGENTS.md in the source repository.
