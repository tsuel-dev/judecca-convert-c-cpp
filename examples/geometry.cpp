#include <iostream>
#include <algorithm>

constexpr int PAD = 4;

class Rect {
public:
    int w;
    int h;

    Rect(int width, int height) : w(width), h(height) {}

    int perimeter() const {
        return 2 * (w + h);
    }
};

int main() {
    Rect r(10, 15);
    int p = r.perimeter();
    int bounded = std::min(p, 100);
    // perimeter = 50, bounded = 50, + PAD(4) = 54
    int total = bounded + PAD;
    std::cout << total << std::endl;
    return total;
}
