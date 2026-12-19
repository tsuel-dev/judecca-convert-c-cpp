JUDECCA_BIN ?= judeccaFIR
BUNDLE      := judconv_c_cpp.jud
BIN         := judconv-c-cpp
SRCS        := src/core.jud src/emitters.jud src/parser_c_cpp.jud src/main.jud

.PHONY: all bundle build test release clean

all: build

bundle: $(SRCS)
	@cat $(SRCS) > $(BUNDLE)
	@fn_cnt=$$(grep -c '^:[a-zA-Z_][a-zA-Z0-9_]*<' $(BUNDLE)); \
	sz=$$(wc -c < $(BUNDLE)); \
	echo "Bundled $(BUNDLE): $$fn_cnt functions, $$sz bytes"; \
	if [ "$$fn_cnt" -gt 127 ]; then \
		echo "ERROR: function count ($$fn_cnt) exceeds Judecca-FIR 128-function limit" >&2; \
		exit 1; \
	fi; \
	if [ "$$sz" -ge 65025 ] && [ "$$sz" -le 65534 ]; then \
		echo "ERROR: bundle size ($$sz) falls inside Judecca-FIR surface normalizer dead zone [65025, 65534]" >&2; \
		exit 1; \
	fi

build: $(BUNDLE)
	@jbin="$$(command -v "$(JUDECCA_BIN)" || echo "$(JUDECCA_BIN)")"; \
	rt="$${JUDECCA_STDLIB_RT_C:-}"; \
	if [ -z "$$rt" ]; then \
		cand="$$(dirname "$$jbin")/runtime/fir_stdlib_rt.c"; \
		if [ -f "$$cand" ]; then rt="$$cand"; fi; \
	fi; \
	if [ -n "$$rt" ]; then \
		JUDECCA_STDLIB_RT_C="$$rt" "$$jbin" build $(BUNDLE) --with-stdlib -o $(BIN); \
	else \
		"$$jbin" build $(BUNDLE) --with-stdlib -o $(BIN); \
	fi
	@ls -lh $(BIN)

test: bundle build
	JUDECCA_BIN="$(JUDECCA_BIN)" bash tests/run_e2e.sh

release: bundle build
	@mkdir -p dist
	@cp $(BIN) dist/$(BIN)
	@cp $(BUNDLE) dist/$(BUNDLE)
	@(cd dist && sha256sum $(BIN) $(BUNDLE) > SHA256SUMS.txt)
	@ls -lh dist/

clean:
	rm -rf $(BIN) dist build out
