(() => {
  const adapters = [];

  function matchScore(adapter, locationValue, documentValue) {
    if (typeof adapter.match === "function") {
      const score = Number(adapter.match({
        location: locationValue,
        document: documentValue,
      }));
      return Number.isFinite(score) ? Math.max(0, score) : 0;
    }
    return typeof adapter.supports === "function" && adapter.supports(locationValue)
      ? 1
      : 0;
  }

  globalThis.CareerCompanionAdapters = {
    register(adapter) {
      if (
        !adapter?.id
        || typeof adapter.snapshot !== "function"
        || (typeof adapter.match !== "function" && typeof adapter.supports !== "function")
      ) {
        throw new Error("平台适配器缺少标识、匹配器或snapshot方法");
      }
      if (adapters.some((existing) => existing.id === adapter.id)) {
        throw new Error(`平台适配器标识重复：${adapter.id}`);
      }
      adapters.push(adapter);
    },

    resolve(locationValue, documentValue = globalThis.document) {
      const ranked = adapters
        .map((adapter) => ({
          adapter,
          score: matchScore(adapter, locationValue, documentValue),
        }))
        .filter((item) => item.score > 0)
        .sort((left, right) => right.score - left.score);
      if (!ranked.length) return null;
      if (ranked.length > 1 && ranked[0].score === ranked[1].score) return null;
      return ranked[0].adapter;
    },
  };
})();
