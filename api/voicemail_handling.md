- While we are playing the initial greeting, we would listen to what the other end is playing and determine
    - Whether its a voicemail or call screening or a person
        - Voicemail -> Leave a pre configured message and drop the call
        - Call screening -> say the screening message - like (I am xxx calling for yyy) - which can be confugured once the screener has played out its message (typically - if you tell me your name and reason for calling, i will see if thie person is available) is done . After we play out a pre configured announcement, the phone actually rings and the user answers the phone. So, we should ideally not speak anything unless the user has answered the phone
        - Conversation -> A person actually answers phone

- Other subtleties
    - The person can actually pick up their phone in between voicemail or screener message - so we have to handle that
    - The configuration will go in workflow settings where we have a basic voicemail prompt. We will remove the prompt from the UI and put the message that the agent should leave once they determine its voicemail, and also provide an option to leave the screener message

## Phone menus (IVR)

`ivr_action` in the workflow's `voicemail_detection` decides what happens when a phone menu answers.

- `hangup` (default): disconnect, disposition `ivr_detected`.
- `navigate`: pick the key that reaches a person from the menu text (`api/services/pipecat/ivr_digit.py`: front desk, reception, operator, guest services, reservations, "dial 0 for assistance"), send that one keypad tone, and listen again with the screening wait. A person's reply releases the call to the workflow opening; another menu presses again, up to `ivr_max_presses` (default 3, max 6). A menu that names no way to reach a person, an exhausted press budget or a failed press hangs up as `ivr_detected`. Only digits are ever sent, and only the digit and press count are added to `gathered_context.ivr_navigation`.
