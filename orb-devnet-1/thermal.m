#import <Foundation/Foundation.h>
#include <time.h>
int main(void) {
    @autoreleasepool {
        NSProcessInfo *p=[NSProcessInfo processInfo];
        printf("%lld,%ld,%d\n",(long long)time(NULL),(long)p.thermalState,(int)p.lowPowerModeEnabled);
    }
    return 0;
}
