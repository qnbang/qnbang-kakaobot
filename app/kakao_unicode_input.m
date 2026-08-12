// Minimal native Unicode input helper for KakaoTalk's custom text editor.
// It only types the requested Unicode text; it never sends a message.
#import <ApplicationServices/ApplicationServices.h>
#import <Foundation/Foundation.h>

static void postText(NSString *text) {
    NSUInteger length = text.length;
    if (length == 0) return;
    unichar *buffer = calloc(length, sizeof(unichar));
    [text getCharacters:buffer range:NSMakeRange(0, length)];
    CGEventRef down = CGEventCreateKeyboardEvent(NULL, 0, true);
    CGEventKeyboardSetUnicodeString(down, (UniCharCount)length, buffer);
    CGEventPost(kCGSessionEventTap, down);
    CFRelease(down);
    CGEventRef up = CGEventCreateKeyboardEvent(NULL, 0, false);
    CGEventKeyboardSetUnicodeString(up, (UniCharCount)length, buffer);
    CGEventPost(kCGSessionEventTap, up);
    CFRelease(up);
    free(buffer);
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (!CGPreflightPostEventAccess()) {
            fprintf(stderr, "INPUT_MONITORING_NOT_GRANTED\\n");
            return 2;
        }
        if (argc != 2) {
            fprintf(stderr, "usage: kakao_unicode_input <text>\\n");
            return 64;
        }
        NSString *text = [NSString stringWithUTF8String:argv[1]];
        if (!text) return 65;
        postText(text);
    }
    return 0;
}
