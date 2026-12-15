# RStudio Server on top of a project's runner image (`lab.sh rstudio <project>`), so code edited and run in
# RStudio uses exactly the runner's R and packages. No coding agents. Built automatically when missing or
# when the runner image has changed.
# Needs a rocker image (rocker/r-ver, rocker/ml, ...) as the runner's base: it uses rocker's install script.
ARG BASE
FROM ${BASE}
USER root
RUN test -x /rocker_scripts/install_rstudio.sh \
      || { echo "lab: the runner image is not based on rocker; add RStudio to its Containerfile instead" >&2; exit 1; } \
    && /rocker_scripts/install_rstudio.sh
EXPOSE 8787
CMD ["/init"]
