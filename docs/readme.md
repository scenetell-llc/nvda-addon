# SceneTell for NVDA

SceneTell writes and voices audio description for your videos. This add-on brings it into NVDA: select a video in
File Explorer, press NVDA+Alt+D, and NVDA tells you when the described version is ready to download.

<!-- images -->
One key does it all: NVDA+Alt+D describes whatever is selected, a video or an image. NVDA+Alt+A opens the SceneTell
menu for everything else.
<!-- end -->
<!-- no images -->
One key does it all: NVDA+Alt+D describes the videos that are selected. NVDA+Alt+A opens the SceneTell menu for
everything else.
<!-- end -->

## Getting started

1. Press NVDA+Alt+D on any video in File Explorer. Or press NVDA+Alt+A, then A for Account, then I for Sign in.
2. A window shows a short code. Press Enter to open SceneTell in your browser, and sign in if it asks.
3. Check that the browser shows the same code, then choose Approve.

The window closes by itself and NVDA says "Signed in to SceneTell." The add-on never sees your password. You stay
signed in on this computer until you sign out, or until you change your SceneTell password.

## Describing videos

<!-- images -->
In File Explorer, select one or more videos and press NVDA+Alt+D. With nothing selected, the key opens a standard
Open dialog, where you choose a video or an image.
<!-- end -->
<!-- no images -->
In File Explorer, select one or more videos and press NVDA+Alt+D. With nothing selected, the key opens a standard
Open dialog, where you choose the videos.
<!-- end -->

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

<!-- images -->
## Describing images

Select an image in File Explorer and press NVDA+Alt+D. NVDA says "Describing" and the image's name, and the image
goes to SceneTell at once. A window with the image's name opens, and says that SceneTell is describing the image. When
the description is in, NVDA reads it aloud, and you can read it line by line in the window. The window has buttons to
ask a question about the image, Alt+A, to have it described again, Alt+G, and to copy the description, Alt+C. Alt+D
goes back to the description, and Escape closes the window. Describe again and Copy are unavailable until the
description is in.

Description length, in the add-on's settings, chooses what you get:

- Short is one paragraph with what matters most in the image. It takes about three seconds. Your free image descriptions
  are short ones, and once they are used, each costs credits.
- Long is everything in the image, with all its text word for word. It takes about eight seconds, and it always costs
  credits, more than a short one. Choose it for documents, charts and anything with small print, because a short
  description only sums up a long text, and questions about it can miss what is printed small.

An image that is in your image history is never sent or charged for twice. Press NVDA+Alt+D on it, and its
description comes from the history at once, even when you're offline. For a new description, choose Describe again in
its window. That uses a free description or credits, as any image does, and the old description stays in the
history. An image is also described anew when its file has changed, or when you have changed NVDA's language, the
description length or the adult content setting.

Press NVDA+Alt+D twice quickly to talk about the image instead. The second press sends nothing more. It opens the
question window on the image that is being described, so you can type a question straight away. Your question is
sent as soon as the description is in, and NVDA speaks the answer. If the image isn't described, or the question
can't be sent, it stays in the question box, and the conversation box says why. In the question window, Alt+Q goes to
the question box and Alt+C to the conversation. Enter, or Alt+A for Ask, sends a question once you've written one.

Two more settings choose what one press does: whether the window opens, and whether NVDA reads the description aloud
when it is ready. The window's "Do not show this window again" checkbox turns the window off too. With both off,
NVDA says when the image is described, and you find it in Image history.

When several images are selected, four are described at the same time, and one window holds them all: each image's
name and description, in order, the focused one first. NVDA says how many there are, and reads each image's name and
description in that order. A second press talks about the focused image. An image SceneTell can't read gets SceneTell's reason in place of its
description, and the rest are still described. If something else goes wrong, such as a lost connection, NVDA says so
once, sends no more of the images, and says how many were not described. When videos and images are selected
together, the videos go ahead and the images are left out.

You don't have to wait for one image before you press NVDA+Alt+D on the next. Each press has a window of its own, and
while several images are on their way, NVDA says the name before each description it reads. The add-on sends five
of your images at a time. With five on their way, NVDA says "Queued", and the next one starts when one of them is done.

The Images submenu of the SceneTell menu, NVDA+Alt+A then I, describes more than the files you select. Each item has
a letter, so NVDA+Alt+A, then I, then S describes the screen:

- Describe file, F: the image selected in File Explorer, or anywhere else an image file that you choose in a standard
  Open dialog.
- Describe screen, S: what's on the monitor of the window you're in.
- Describe navigator object, N: just the object NVDA's navigator is on, such as a picture in a web page or a button
  with no label.
- Describe clipboard, C: an image you've copied from a browser or anywhere else, or image files copied in File
  Explorer.
- Ask about last image, A: a window with the description and a box for a question, such as "What does the sign
  say?" NVDA speaks each answer, and the window keeps the whole conversation. SceneTell keeps the image for an hour
  after it was last used, so a question sends only your words.
- History, H: every image SceneTell has described for you. See "Image history" below.

These work with Screen Curtain on, through the same Windows screen capture NVDA's own text recognition uses. On a
computer where Windows doesn't offer it, NVDA says so, and you can turn Screen Curtain off with NVDA+Control+Escape.
Each of these commands can have a key of its own in Input Gestures. Press such a key twice quickly, and the question
window opens on what is being described, as with NVDA+Alt+D.

### Image history

Press NVDA+Alt+A, then I for Images, then H for History, for every image SceneTell has described for you, newest
first, with its description in a few words and when it was described. They stay there when NVDA or Windows restarts,
until you delete them. The history belongs to the SceneTell account you're signed in to. Another account that signs in
on this computer has its own.

- Press Tab from the list, or Alt+Q, for the image's description, with your questions and the answers. Alt+I goes
  back to the list.
- Press Enter, or choose Ask a question, Alt+A, to ask about the image again.
- Type in Filter, Alt+L, to find images by anything in their names, descriptions, questions or answers. When you
  stop typing, NVDA says how many images are shown, such as "3 of 12 images shown."
- Copy, Alt+C, copies the description with the questions and answers.
- Delete, Alt+D, takes the image out of the history. Delete history, Alt+H, deletes the whole history, after asking
  you.
- The Applications key, or Shift+F10, on an image lists Ask a question, Copy and Delete too.

Buttons with nothing to act on are disabled, so Tab skips them.

Press NVDA+Alt+D on an image that is here already, and it moves to the top of the list.

You can ask about an image however old it is. SceneTell lets an image go an hour after its last use. Then the add-on
sends it again from its file, at no charge, and asks your question. If SceneTell can't take it back, NVDA asks before
describing the image again, because that uses a free description or credits. If the file has been moved, changed or
deleted, NVDA says so, and nothing is charged. A picture of the screen, the navigator object or the clipboard has no
file, so after that hour you can read about it but not ask, unless you describe it again.

#### What is saved, and how to delete it

- Each SceneTell account has its own file on this computer, in `%LOCALAPPDATA%\SceneTell\NVDA image history`.
- A portable copy of NVDA keeps the files with its own settings instead, in `userConfig\sceneTell\imageHistory` in
  the copy's folder. So your history goes where the copy goes, and nothing of it stays on a computer you used the
  copy on. If you make a new portable copy from that one and have NVDA copy your configuration, the history is
  copied too.
- If you install NVDA from a portable copy and have it copy your configuration, your history comes along. The
  installed copy moves it to its own place when it starts, adds it to any history that is already there, and leaves
  nothing of it in NVDA's configuration folder.
- For each image it has the name, when it was described, the description, your questions and the answers, and the
  language, length and adult content setting it was described with.
- The pictures themselves are never saved. The history has only where the image's file was, and a fingerprint of it,
  which tells whether the file is still the same, and whether an image is one you had described before.
- The file isn't encrypted. Anyone who can open your files on this computer, or the folder of your portable copy,
  can read it.
- To delete all of yours, choose Delete history in Image history, or Delete image history in the add-on's settings. If
  another copy of NVDA has the file open, the file stays but is emptied.
- To stop saving, turn off "Save new image descriptions in the image history" in the add-on's settings. New images
  then stay in Image history only until NVDA restarts. What was saved before stays until you delete it.
- When you sign out of SceneTell, NVDA says how many image descriptions are saved and lets you keep or delete them.
  Pressing Enter keeps them, and they are there again when you sign in. If your sign-in ends in any other way, the
  history stays.

<!-- end -->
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

<!-- images -->
- NVDA+Alt+D describes what is selected, and asks what to describe when nothing is. Pressed twice quickly on an image,
  it opens the question window about that image. It works in File Explorer and on the desktop. Everywhere else the key
  is left alone, for NVDA and your other add-ons.
- NVDA+Alt+A opens the SceneTell menu, from anywhere. You can arrow through it, or press an item's letter straight
  after NVDA+Alt+A. A letter runs its item at once, or opens its submenu, where one more letter runs an item. So
  NVDA+Alt+A, then I, then S describes the screen.
<!-- end -->
<!-- no images -->
- NVDA+Alt+D describes the videos that are selected, and asks which videos to describe when none is. It works in File
  Explorer and on the desktop. Everywhere else the key is left alone, for NVDA and your other add-ons.
- NVDA+Alt+A opens the SceneTell menu, from anywhere. You can arrow through it, or press an item's letter straight
  after NVDA+Alt+A. A letter runs its item at once, or opens its submenu, where one more letter runs an item. So
  NVDA+Alt+A, then V, then P says what the selected videos would cost.
<!-- end -->

The menu, with each item's letter:

- N: New job, the full form
- J: Jobs and downloads
- V: Videos
    - D: Describe video, the selected videos or ones you choose
    - N: New job from a link, on the website
    - P: Price check, what the selected videos would cost
    - C: Check for finished jobs now
<!-- images -->
- I: Images
    - F: Describe file
    - S: Describe screen
    - N: Describe navigator object
    - C: Describe clipboard
    - A: Ask about last image
    - H: History, every image described, to read or ask about again
<!-- end -->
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
<!-- images -->

For images, you can choose short or long descriptions, whether the description window opens, whether NVDA reads the
description when it is ready, whether adult content is described, and whether new descriptions are saved in the image
history. Delete image history deletes every one saved for your account at once, after asking you. It is available
while you're signed in.
<!-- end -->

## When the add-on is out of date

SceneTell can stop serving an older version of the add-on, when that version would get something wrong. Then whatever
you ask of SceneTell says "This version of the SceneTell add-on is out of date and can't be used. Update it in the
Add-on Store, in NVDA's Tools menu." and does nothing else. Finished jobs are no longer announced or downloaded
either. Your jobs carry on at SceneTell meanwhile, and their files are there for you after the update.

To update, open the NVDA menu, then Tools, then Add-on store, and go to the Updatable add-ons tab.

<!-- images -->
These still work: the settings, this guide, Copy support info, the image history, Open SceneTell's website and signing
out.
<!-- end -->
<!-- no images -->
These still work: the settings, this guide, Copy support info, Open SceneTell's website and signing out.
<!-- end -->

## Privacy and security

- Your sign-in is kept in Windows Credential Manager, encrypted, not in NVDA's settings files. You can see it there
  as "SceneTell NVDA add-on".
<!-- images -->
- Image descriptions, and your questions about them, are saved in a file that isn't encrypted, on this computer or
  in the folder of a portable copy of NVDA. The pictures aren't. See "What is saved, and how to delete it" above.
<!-- end -->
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
