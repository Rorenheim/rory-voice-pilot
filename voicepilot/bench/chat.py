"""Does the window after a command tell "the next command" from the TV and from people in the room?

    python3 -m voicepilot.bench.chat
"""

from __future__ import annotations

import statistics
import time

FOR_RORY = ["search for Legend of Zelda", "scroll down a bit", "click the first one", "now make it full screen",
            "no, go back", "close it again", "type lofi beats", "and turn on dark mode", "a little more",
            "no that's too quiet", "put it back to fifty", "mute it", "what time is it", "pause the music",
            "send Alex a message", "who's online", "invite Sam to my game", "actually close that",
            "set the frame limit to 60", "how long have I played it", "wait, I meant Hollow Knight", "is it on HDR",
            "take a screenshot", "uh and turn the brightness down please", "the second video", "just say hi to Alex",
            "louder", "quit the game", "press enter", "open the store"]
NOT_FOR_RORY = ["welcome back to the channel, today we're looking at five hidden gems", "don't forget to like and subscribe",
                "he said he'd be here by eight but you know how he is", "mom, where are my shoes", "did you feed the cat",
                "I think we should order pizza tonight", "the president said on Tuesday that the talks would continue",
                "yeah I know, I told her the same thing", "honey can you come here for a second", "we have to get out of here now",
                "I'll call you back in five minutes, I'm in the middle of something", "enemy spotted on the left",
                "you will never defeat me, son of Hades", "oh come on, that was so close", "hold on, someone's at the door",
                "and that's why the engine is overheating, folks", "it's going to rain all weekend with highs of twelve degrees",
                "she never even called me back", "reload, reload, behind you", "so anyway I was at the supermarket yesterday",
                "okay guys let's jump right into it", "what do you want for dinner", "ha, did you see that",
                "this video is sponsored by", "leave the gun, take the cannoli", "are you coming to bed soon",
                "we need backup at the north gate", "I can't believe he did that", "put your jacket on, we're leaving",
                "close the window, it's freezing in here"]


# Written after the wording was chosen, and never used to change it.
FRESH_FOR = ["go to subscriptions", "make it bigger", "nah the other one", "find me something funny to watch", "put on some jazz", "skip this one",
             "can you check the weather", "what's my battery at", "open it in the store", "not that, the one below", "turn everything off",
             "remind me in twenty minutes", "is anyone playing right now", "add it to my wishlist", "write good night to Kim", "bring it down a notch",
             "next page", "how much space is left", "switch to my headphones", "delete that and type cyberpunk"]
FRESH_NOT = ["the suspect was last seen leaving the building", "hey guys what's up, it's me again", "grandma called earlier", "you left the milk out again",
             "for the honor of the king", "smash that bell icon", "I was thinking we could visit them on Sunday", "he's right behind the wall, careful",
             "nobody expected this from a first time director", "did you brush your teeth", "pass me the remote will you", "that boss is so annoying",
             "the new phone costs twelve hundred dollars", "why are you still awake", "next up on channel four", "I'm so tired today",
             "drop your weapon and put your hands up", "she's turning three in March", "wow, look at those graphics", "stay with me, soldier"]


def main() -> None:
    from voicepilot.voice import recovery

    for name, mine, others in (("chosen on", FOR_RORY, NOT_FOR_RORY), ("fresh", FRESH_FOR, FRESH_NOT)):
        took, wrong = [], {True: [], False: []}
        for want, rows in ((True, mine), (False, others)):
            for said in rows:
                started = time.monotonic()
                got = recovery.meant_for_rory(said)
                took.append(time.monotonic() - started)
                if got is not want:
                    wrong[want].append(said)
        print(f"{name}: next command {len(mine) - len(wrong[True])}/{len(mine)}, missed {wrong[True]}")
        print(f"  others ignored {len(others) - len(wrong[False])}/{len(others)}, wrongly taken {wrong[False]}, median {statistics.median(took):.2f} s")


if __name__ == "__main__":
    main()
