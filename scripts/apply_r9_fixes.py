#!/usr/bin/env python3
"""Apply reviewed Buddy R9 fixes to the extracted source tree before CI build."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("Usage: apply_r9_fixes.py <Buddy_R5_Performance_Source>")

root = Path(sys.argv[1])
matcher_path = root / "app/src/main/java/com/buddy/personalassistant/BuddyContactMatcher.kt"
matcher = matcher_path.read_text(encoding="utf-8")
old_match = (
    "        if (normalName in qAliases) return 100\n"
    "        if (nameTokens.any { it in qAliases }) return 95\n"
)
new_match = (
    "        // Exact spelling outranks relationship aliases so an exact name wins.\n"
    "        if (normalName == normalize(query)) return 100\n"
    "        if (normalName in qAliases) return 95\n"
    "        if (nameTokens.any { it in qAliases }) return 95\n"
)
if old_match in matcher:
    matcher = matcher.replace(old_match, new_match, 1)
elif new_match not in matcher:
    raise SystemExit("Expected contact-matcher code was not found; refusing to patch unknown source.")
matcher_path.write_text(matcher, encoding="utf-8")

parser_path = root / "app/src/main/java/com/buddy/personalassistant/CommunicationIntentParser.kt"
parser = parser_path.read_text(encoding="utf-8")
replacements = [
    (
        "CommunicationRequest.WhatsApp(cleanRecipient(who), body.trim())",
        "CommunicationRequest.WhatsApp(cleanRecipient(who), cleanMessageBody(body, text))",
    ),
    (
        "CommunicationRequest.Email(cleanRecipient(m.groupValues[1]), m.groupValues[2].trim())",
        "CommunicationRequest.Email(cleanRecipient(m.groupValues[1]), cleanMessageBody(m.groupValues[2], text))",
    ),
    (
        "val body = m.groupValues[2].trim()",
        "val body = cleanMessageBody(m.groupValues[2], text)",
    ),
]
for old, new in replacements:
    if old in parser:
        parser = parser.replace(old, new, 1)
    elif new not in parser:
        raise SystemExit("Expected message-parser code was not found; refusing to patch unknown source.")

marker = "    fun parseLineChoice(raw: String): Int? {\n"
helper = r'''    /**
     * A speech recogniser may append a question mark to a polite command whose
     * "that" clause is the intended message body. Explicit "saying" and
     * colon-delimited message content keep their punctuation unchanged.
     */
    private fun cleanMessageBody(body: String, command: String): String {
        val trimmed = body.trim()
        val thatClause = Regex("\\bthat\\b", RegexOption.IGNORE_CASE).containsMatchIn(command)
        val explicitSaying = Regex("\\bsaying\\b", RegexOption.IGNORE_CASE).containsMatchIn(command)
        return if (thatClause && !explicitSaying && trimmed.endsWith("?")) {
            trimmed.dropLast(1).trimEnd()
        } else trimmed
    }

'''
if marker in parser and "private fun cleanMessageBody" not in parser:
    parser = parser.replace(marker, helper + marker, 1)
elif "private fun cleanMessageBody" not in parser:
    raise SystemExit("Could not find parser insertion point.")
parser_path.write_text(parser, encoding="utf-8")
print("Applied R9 exact-contact priority and polite-command punctuation fixes.")

router_path = root / "app/src/main/java/com/buddy/personalassistant/CommunicationRouter.kt"
router = router_path.read_text(encoding="utf-8")
old_lines = '''    fun activeLineLabels(context: Context): List<String> = runCatching {
        context.getSystemService(SubscriptionManager::class.java)?.activeSubscriptionInfoList.orEmpty()
            .sortedBy { it.simSlotIndex }.map { "Line ${it.simSlotIndex + 1}: ${it.displayName}" }
    }.getOrDefault(emptyList())
'''
new_lines = '''    fun activeLineLabels(context: Context): List<String> {
        if (context.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) {
            return emptyList()
        }
        return runCatching {
            context.getSystemService(SubscriptionManager::class.java)?.activeSubscriptionInfoList.orEmpty()
                .sortedBy { it.simSlotIndex }.map { "Line ${it.simSlotIndex + 1}: ${it.displayName}" }
        }.getOrDefault(emptyList())
    }
'''
if old_lines in router:
    router = router.replace(old_lines, new_lines, 1)
elif new_lines not in router:
    raise SystemExit("Expected activeLineLabels implementation was not found; refusing to patch unknown source.")
router_path.write_text(router, encoding="utf-8")
print("Added an explicit READ_PHONE_STATE check before listing SIM lines.")

# Android exposes userSelectedOutgoingPhoneAccount from API 29. On older
# supported devices, only use a phone account when exactly one is available.
router_path = root / "app/src/main/java/com/buddy/personalassistant/CommunicationRouter.kt"
router = router_path.read_text(encoding="utf-8")
old_account = """            val selected = if (line == null) {
                telecom.userSelectedOutgoingPhoneAccount ?: handles.singleOrNull()
            } else {
"""
new_account = """            val selected = if (line == null) {
                // API 29+ exposes the user's selected outgoing account.
                if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.Q) {
                    telecom.userSelectedOutgoingPhoneAccount ?: handles.singleOrNull()
                } else {
                    handles.singleOrNull()
                }
            } else {
"""
if old_account in router:
    router = router.replace(old_account, new_account, 1)
elif new_account not in router:
    raise SystemExit("Expected default outgoing phone-account code was not found; refusing to patch unknown source.")
router_path.write_text(router, encoding="utf-8")
print("Added API 29 guard for user-selected call account.")

# SmsManager.createForSubscriptionId is API 31+. Retain explicit-SIM support
# on earlier supported devices with the API 22 static factory.
old_sms = "            val manager = subscription?.let { baseManager.createForSubscriptionId(it.subscriptionId) } ?: baseManager"
new_sms = """            val manager = subscription?.let {
                if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.S) {
                    baseManager.createForSubscriptionId(it.subscriptionId)
                } else {
                    SmsManager.getSmsManagerForSubscriptionId(it.subscriptionId)
                }
            } ?: baseManager"""
if old_sms in router:
    router = router.replace(old_sms, new_sms, 1)
elif new_sms not in router:
    raise SystemExit("Expected SMS manager selection code was not found; refusing to patch unknown source.")
router_path.write_text(router, encoding="utf-8")
print("Added API 31-compatible SMS manager selection.")

# Phone and SMS permissions should not make telephony hardware mandatory for
# installing Buddy on devices that do not have a cellular modem.
manifest_path = root / "app/src/main/AndroidManifest.xml"
manifest_text = manifest_path.read_text(encoding="utf-8")
feature = '    <uses-feature android:name="android.hardware.telephony" android:required="false" />\\n'
if feature not in manifest_text:
    marker = "    <queries>\\n"
    if marker not in manifest_text:
        raise SystemExit("Could not find Android manifest insertion point for optional telephony feature.")
    manifest_text = manifest_text.replace(marker, feature + marker, 1)
    manifest_path.write_text(manifest_text, encoding="utf-8")
print("Added optional telephony hardware declaration.")
