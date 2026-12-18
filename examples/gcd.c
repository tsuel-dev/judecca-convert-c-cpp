#include <stdio.h>
#define BONUS 100

int gcd(int a, int b) {
    while (b != 0) {
        int t = a % b;
        a = b;
        b = t;
    }
    return a;
}

int main(void) {
    int vals[4] = {12, 18, 24, 30};
    int acc = 0;
    for (int i = 0; i < 4; i++) {
        acc += vals[i];
    }
    int g = gcd(48, 18);
    // acc(84) + g(6) + BONUS(100) = 190
    int ans = acc + g + BONUS;
    printf("%d\n", ans);
    return ans;
}
