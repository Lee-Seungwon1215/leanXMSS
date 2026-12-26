#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
int main(void) { @autoreleasepool { id<MTLDevice> d = MTLCreateSystemDefaultDevice(); if(!d) return 2; printf("%s\n", [[d name] UTF8String]); return 0; } }
