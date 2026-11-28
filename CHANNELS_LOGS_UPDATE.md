# Happy Key Bot v12 — Force Channel & Operational Logs

## Force channel
- First-time users are gated until they join the configured force channel.
- The bot shows a Join button and a Verify Membership button.
- Membership is checked with Telegram `getChatMember`.
- After successful verification, `force_channel_verified` is stored on the user.
- Changing the force channel resets verification for non-admin users.

Admin commands:
- `/setforcechannel CHAT_ID INVITE_LINK`
- `/disableforcechannel`
- `/channelsettings`

For a private channel, forward a post from the channel to the bot and reply to the forwarded post with `/setforcechannel INVITE_LINK` to capture the channel ID automatically.

## Log channel
The requested log channel link is preconfigured:
`https://t.me/happy_key_official`

Telegram's Bot API cannot derive a private channel's numeric chat ID from an invite link. The bot therefore stores the link but needs the numeric chat ID before it can post logs.

Admin setup:
- `/setlogchannel CHAT_ID [LINK]`
- Or forward a post from the private log channel and reply with `/setlogchannel`.

The bot logs events such as:
- New user joined
- Force-channel verification
- New service order
- Completed service purchase
- Funds added to reseller wallet

The bot should be added to the log channel (preferably as an administrator) so it can send messages.
