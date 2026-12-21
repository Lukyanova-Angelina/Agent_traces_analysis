# ============================================================
#  Сборка отчёта и презентации. Движок — XeLaTeX.
#  make          — собрать все 4 PDF (report_honest/demo, slides_honest/demo)
#  make reports  — только отчёт
#  make slides   — только презентацию
#  make clean    — удалить вспомогательные файлы
#  (latexmk тоже подойдёт: latexmk -xelatex report_honest.tex)
# ============================================================
XELATEX ?= xelatex
FLAGS   := -interaction=nonstopmode -halt-on-error

REPORTS := report_honest report_demo
SLIDES  := slides/slides_honest slides/slides_demo

.PHONY: all reports slides clean

all: reports slides

reports: $(addsuffix .pdf,$(REPORTS))
slides:  $(addsuffix .pdf,$(SLIDES))

report_honest.pdf: report_honest.tex report.tex metrics.tex
	$(XELATEX) $(FLAGS) report_honest.tex
	$(XELATEX) $(FLAGS) report_honest.tex

report_demo.pdf: report_demo.tex report.tex metrics.tex
	$(XELATEX) $(FLAGS) report_demo.tex
	$(XELATEX) $(FLAGS) report_demo.tex

slides/slides_honest.pdf: slides/slides_honest.tex slides/slides.tex metrics.tex
	cd slides && $(XELATEX) $(FLAGS) slides_honest.tex
	cd slides && $(XELATEX) $(FLAGS) slides_honest.tex

slides/slides_demo.pdf: slides/slides_demo.tex slides/slides.tex metrics.tex
	cd slides && $(XELATEX) $(FLAGS) slides_demo.tex
	cd slides && $(XELATEX) $(FLAGS) slides_demo.tex

clean:
	rm -f *.aux *.log *.out *.toc *.nav *.snm *.synctex.gz *.fls *.fdb_latexmk
	rm -f slides/*.aux slides/*.log slides/*.out slides/*.nav slides/*.snm slides/*.synctex.gz
