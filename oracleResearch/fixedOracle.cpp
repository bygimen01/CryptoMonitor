#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

struct Line {
    double slope = 0.0;
    double intercept = -std::numeric_limits<double>::infinity();
    int trades = 0;
    double evaluate(double price) const { return slope * price + intercept; }
};

class PriceEnvelope {
    std::vector<double> prices;
    std::vector<Line> tree;
    void insertLine(Line candidate, int node, int left, int right) {
        const int middle = left + (right-left)/2;
        const bool betterLeft = candidate.evaluate(prices[left]) > tree[node].evaluate(prices[left]);
        const bool betterMiddle = candidate.evaluate(prices[middle]) > tree[node].evaluate(prices[middle]);
        if (betterMiddle) std::swap(candidate, tree[node]);
        if (left == right) return;
        if (betterLeft != betterMiddle) insertLine(candidate, node*2, left, middle);
        else insertLine(candidate, node*2+1, middle+1, right);
    }
    Line queryLine(int index, int node, int left, int right) const {
        Line result = tree[node];
        if (left == right) return result;
        const int middle = left + (right-left)/2;
        const Line other = index <= middle ? queryLine(index, node*2, left, middle)
                                          : queryLine(index, node*2+1, middle+1, right);
        if (other.evaluate(prices[index]) > result.evaluate(prices[index])) result = other;
        return result;
    }
public:
    explicit PriceEnvelope(std::vector<double> values) : prices(std::move(values)) {
        std::sort(prices.begin(), prices.end());
        prices.erase(std::unique(prices.begin(), prices.end()), prices.end());
        tree.resize(prices.size()*4+4);
    }
    void insert(Line candidate) { insertLine(candidate, 1, 0, static_cast<int>(prices.size())-1); }
    Line query(double price) const {
        const int index = static_cast<int>(std::lower_bound(prices.begin(), prices.end(), price)-prices.begin());
        return queryLine(index, 1, 0, static_cast<int>(prices.size())-1);
    }
};

int main(int argumentCount, char** arguments) {
    if (argumentCount != 2) throw std::invalid_argument("Provide round trip cost factor");
    const double factor = std::stod(arguments[1]);
    if (!(factor > 0 && factor <= 1)) throw std::invalid_argument("Invalid factor");
    std::int32_t rows, assets;
    std::cin.read(reinterpret_cast<char*>(&rows), sizeof(rows));
    std::cin.read(reinterpret_cast<char*>(&assets), sizeof(assets));
    if (rows < 2 || assets < 1) throw std::invalid_argument("Invalid dimensions");
    std::vector<double> values(static_cast<std::size_t>(rows)*assets);
    std::cin.read(reinterpret_cast<char*>(values.data()), values.size()*sizeof(double));
    if (!std::cin) throw std::runtime_error("Incomplete price input");
    std::vector<PriceEnvelope> envelopes;
    envelopes.reserve(assets);
    for (int assetIndex=0; assetIndex<assets; ++assetIndex) {
        std::vector<double> prices(rows);
        for (int rowIndex=0; rowIndex<rows; ++rowIndex) {
            prices[rowIndex]=values[static_cast<std::size_t>(rowIndex)*assets+assetIndex];
            if (!std::isfinite(prices[rowIndex]) || prices[rowIndex]<=0) throw std::invalid_argument("Invalid price");
        }
        envelopes.emplace_back(std::move(prices));
    }
    double profit=0;
    int tradeCount=0;
    for (int rowIndex=0; rowIndex<rows; ++rowIndex) {
        for (int assetIndex=0; assetIndex<assets; ++assetIndex) {
            const double price=values[static_cast<std::size_t>(rowIndex)*assets+assetIndex];
            const Line candidate=envelopes[assetIndex].query(price);
            const double proceeds=candidate.evaluate(price);
            if (proceeds>profit+1e-12) {
                profit=proceeds;
                tradeCount=candidate.trades;
            }
        }
        if (rowIndex == rows-1) break;
        for (int assetIndex=0; assetIndex<assets; ++assetIndex) {
            const double price=values[static_cast<std::size_t>(rowIndex)*assets+assetIndex];
            envelopes[assetIndex].insert({factor/price,profit-1,tradeCount+1});
        }
    }
    std::cout << std::setprecision(17) << profit << "," << tradeCount << "\n";
}
