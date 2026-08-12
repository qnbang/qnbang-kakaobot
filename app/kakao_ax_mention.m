// KakaoTalk compose-area adapter. It sets only the editable AX value and
// intentionally has no send action.
#import <ApplicationServices/ApplicationServices.h>
#import <AppKit/AppKit.h>
#import <Foundation/Foundation.h>

static AXUIElementRef attr(AXUIElementRef element, CFStringRef key) {
    CFTypeRef value = NULL;
    return AXUIElementCopyAttributeValue(element, key, &value) == kAXErrorSuccess
        ? (AXUIElementRef)value : NULL;
}

static AXUIElementRef findTextArea(AXUIElementRef element) {
    CFTypeRef role = NULL;
    if (AXUIElementCopyAttributeValue(element, kAXRoleAttribute, &role) == kAXErrorSuccess) {
        BOOL match = CFEqual(role, kAXTextAreaRole);
        CFRelease(role);
        if (match) return (AXUIElementRef)CFRetain(element);
    }
    CFArrayRef children = (CFArrayRef)attr(element, kAXChildrenAttribute);
    if (!children) return NULL;
    AXUIElementRef found = NULL;
    for (CFIndex i = CFArrayGetCount(children) - 1; i >= 0 && !found; i--) {
        found = findTextArea((AXUIElementRef)CFArrayGetValueAtIndex(children, i));
    }
    CFRelease(children);
    return found;
}

static AXUIElementRef findNamedText(AXUIElementRef element, NSString *name) {
    CFTypeRef role = NULL, value = NULL;
    AXUIElementCopyAttributeValue(element, kAXRoleAttribute, &role);
    AXUIElementCopyAttributeValue(element, kAXValueAttribute, &value);
    BOOL match = role && value && CFEqual(role, kAXStaticTextRole) &&
        [(__bridge NSString *)value isEqualToString:name];
    if (role) CFRelease(role); if (value) CFRelease(value);
    if (match) return (AXUIElementRef)CFRetain(element);
    CFArrayRef children = (CFArrayRef)attr(element, kAXChildrenAttribute);
    AXUIElementRef found = NULL;
    for (CFIndex i = 0; children && i < CFArrayGetCount(children) && !found; i++)
        found = findNamedText((AXUIElementRef)CFArrayGetValueAtIndex(children, i), name);
    if (children) CFRelease(children);
    return found;
}

static AXUIElementRef findByDescription(AXUIElementRef element, NSString *description) {
    CFTypeRef value = NULL;
    AXUIElementCopyAttributeValue(element, kAXDescriptionAttribute, &value);
    BOOL match = value && [(__bridge NSString *)value isEqualToString:description];
    if (value) CFRelease(value);
    if (match) return (AXUIElementRef)CFRetain(element);
    CFArrayRef children = (CFArrayRef)attr(element, kAXChildrenAttribute);
    AXUIElementRef found = NULL;
    for (CFIndex i = 0; children && i < CFArrayGetCount(children) && !found; i++)
        found = findByDescription((AXUIElementRef)CFArrayGetValueAtIndex(children, i), description);
    if (children) CFRelease(children);
    return found;
}

static AXUIElementRef candidateList(AXUIElementRef window) {
    CFArrayRef children = (CFArrayRef)attr(window, kAXChildrenAttribute);
    AXUIElementRef found = NULL;
    for (CFIndex i = CFArrayGetCount(children) - 1; children && i >= 0 && !found; i--) {
        AXUIElementRef child = (AXUIElementRef)CFArrayGetValueAtIndex(children, i);
        CFTypeRef role = NULL; AXUIElementCopyAttributeValue(child, kAXRoleAttribute, &role);
        if (role && CFEqual(role, kAXScrollAreaRole)) {
            CFArrayRef sub = (CFArrayRef)attr(child, kAXChildrenAttribute);
            for (CFIndex j = 0; sub && j < CFArrayGetCount(sub); j++) {
                CFTypeRef subrole = NULL; AXUIElementCopyAttributeValue((AXUIElementRef)CFArrayGetValueAtIndex(sub,j), kAXRoleAttribute, &subrole);
                if (subrole && CFEqual(subrole, kAXTableRole)) found = (AXUIElementRef)CFRetain(child);
                if (subrole) CFRelease(subrole);
                if (found) break;
            }
            if (sub) CFRelease(sub);
        }
        if (role) CFRelease(role);
    }
    if (children) CFRelease(children);
    return found;
}

static int nativeClick(CGFloat x, CGFloat y) {
    if (!CGPreflightPostEventAccess()) return 2;
    CGPoint point = CGPointMake(x, y);
    CGEventRef move = CGEventCreateMouseEvent(NULL, kCGEventMouseMoved, point, kCGMouseButtonLeft);
    CGEventRef down = CGEventCreateMouseEvent(NULL, kCGEventLeftMouseDown, point, kCGMouseButtonLeft);
    CGEventRef up = CGEventCreateMouseEvent(NULL, kCGEventLeftMouseUp, point, kCGMouseButtonLeft);
    CGEventPost(kCGHIDEventTap, move);
    CGEventPost(kCGHIDEventTap, down);
    CGEventPost(kCGHIDEventTap, up);
    CFRelease(move); CFRelease(down); CFRelease(up);
    return 0;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc == 4 && strcmp(argv[1], "--click") == 0) {
            return nativeClick(strtod(argv[2], NULL), strtod(argv[3], NULL));
        }
        if (argc == 2 && (strcmp(argv[1], "--probe-arrow") == 0 || strcmp(argv[1], "--press-arrow") == 0)) {
            NSRunningApplication *app = nil;
            for (NSRunningApplication *candidate in NSWorkspace.sharedWorkspace.runningApplications)
                if ([candidate.bundleIdentifier isEqualToString:@"com.kakao.KakaoTalkMac"]) app = candidate;
            if (!app) return 2;
            AXUIElementRef root = AXUIElementCreateApplication(app.processIdentifier);
            CFArrayRef windows = (CFArrayRef)attr(root, kAXWindowsAttribute);
            AXUIElementRef arrow = NULL;
            for (CFIndex i = 0; windows && i < CFArrayGetCount(windows) && !arrow; i++)
                arrow = findByDescription((AXUIElementRef)CFArrayGetValueAtIndex(windows, i), @"moim view ico arrowdown normal");
            if (!arrow) { fprintf(stderr, "ARROW_NOT_FOUND\\n"); return 3; }
            AXValueRef p = (AXValueRef)attr(arrow, kAXPositionAttribute);
            AXValueRef s = (AXValueRef)attr(arrow, kAXSizeAttribute);
            CGPoint point; CGSize size;
            AXValueGetValue(p, kAXValueCGPointType, &point); AXValueGetValue(s, kAXValueCGSizeType, &size);
            printf("%.1f %.1f %.1f %.1f\\n", point.x, point.y, size.width, size.height);
            if (strcmp(argv[1], "--press-arrow") == 0) {
                AXError pressed = AXUIElementPerformAction(arrow, kAXPressAction);
                printf("AXPress=%d\\n", pressed);
                AXUIElementRef ancestor = (AXUIElementRef)attr(arrow, kAXParentAttribute);
                for (int depth = 1; pressed != kAXErrorSuccess && ancestor && depth <= 4; depth++) {
                    pressed = AXUIElementPerformAction(ancestor, kAXPressAction);
                    printf("parent%d_AXPress=%d\\n", depth, pressed);
                    AXUIElementRef next = (AXUIElementRef)attr(ancestor, kAXParentAttribute);
                    CFRelease(ancestor);
                    ancestor = next;
                }
                if (ancestor) CFRelease(ancestor);
                if (pressed != kAXErrorSuccess) {
                    CFArrayRef actions = NULL;
                    AXUIElementCopyActionNames(arrow, &actions);
                    if (actions) {
                        for (CFIndex i = 0; i < CFArrayGetCount(actions); i++)
                            printf("action=%s\\n", [(__bridge NSString *)CFArrayGetValueAtIndex(actions, i) UTF8String]);
                        CFRelease(actions);
                    }
                }
            }
            CFRelease(p); CFRelease(s); CFRelease(arrow); if (windows) CFRelease(windows); CFRelease(root);
            return 0;
        }
        if (argc != 3) { fprintf(stderr, "usage: kakao_ax_mention <room> <text>\\n"); return 64; }
        NSString *room = [NSString stringWithUTF8String:argv[1]];
        NSString *text = [NSString stringWithUTF8String:argv[2]];
        NSRunningApplication *app = nil;
        for (NSRunningApplication *candidate in NSWorkspace.sharedWorkspace.runningApplications) {
            if ([candidate.bundleIdentifier isEqualToString:@"com.kakao.KakaoTalkMac"]) { app = candidate; break; }
        }
        if (!app) { fprintf(stderr, "KAKAO_NOT_RUNNING\\n"); return 2; }
        AXUIElementRef root = AXUIElementCreateApplication(app.processIdentifier);
        CFArrayRef windows = (CFArrayRef)attr(root, kAXWindowsAttribute);
        AXUIElementRef target = NULL;
        for (CFIndex i = 0; windows && i < CFArrayGetCount(windows); i++) {
            AXUIElementRef window = (AXUIElementRef)CFArrayGetValueAtIndex(windows, i);
            CFStringRef title = (CFStringRef)attr(window, kAXTitleAttribute);
            if (title && [(__bridge NSString *)title isEqualToString:room]) target = (AXUIElementRef)CFRetain(window);
            if (title) CFRelease(title);
            if (target) break;
        }
        if (windows) CFRelease(windows);
        if (!target) { CFRelease(root); fprintf(stderr, "ROOM_NOT_OPEN\\n"); return 3; }
        AXUIElementRef input = findTextArea(target);
        if (!input) { CFRelease(target); CFRelease(root); fprintf(stderr, "COMPOSE_AREA_NOT_FOUND\\n"); return 4; }
        AXUIElementSetAttributeValue(input, kAXFocusedAttribute, kCFBooleanTrue);
        AXError result = AXUIElementSetAttributeValue(input, kAXValueAttribute, (__bridge CFTypeRef)text);
        if (result == kAXErrorSuccess) {
            [NSThread sleepForTimeInterval:0.4];
            NSString *name = [text hasPrefix:@"@"] ? [text substringFromIndex:1] : text;
            AXUIElementRef list = candidateList(target);
            AXUIElementRef candidate = list ? findNamedText(list, name) : NULL;
            if (candidate) {
                AXUIElementRef parent = (AXUIElementRef)attr(candidate, kAXParentAttribute);
                AXError pressed = AXUIElementPerformAction(candidate, kAXPressAction);
                if (pressed != kAXErrorSuccess && parent) pressed = AXUIElementPerformAction(parent, kAXPressAction);
                if (pressed != kAXErrorSuccess && parent) {
                    AXUIElementRef grandparent = (AXUIElementRef)attr(parent, kAXParentAttribute);
                    if (grandparent) AXUIElementPerformAction(grandparent, kAXPressAction);
                    if (grandparent) CFRelease(grandparent);
                }
                if (parent) CFRelease(parent);
                CFRelease(candidate);
            }
            if (list) CFRelease(list);
        }
        CFRelease(input); CFRelease(target); CFRelease(root);
        if (result != kAXErrorSuccess) { fprintf(stderr, "SET_VALUE_FAILED:%d\\n", result); return 5; }
        return 0;
    }
}
