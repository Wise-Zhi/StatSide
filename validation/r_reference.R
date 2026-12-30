# Base R only. Input is the fixed synthetic survey's 24 numeric columns.
survey <- read.csv(file("stdin"), colClasses = "numeric", na.strings = "NA",
                   check.names = FALSE)
stopifnot(identical(names(survey), c("gender", "grade", paste0("Q", 1:22))),
          nrow(survey) == 326L, all(survey$gender %in% 1:2),
          all(survey$grade %in% 1:4))

# Require all items for each total, as in SUM.10 and SUM.12.
survey$Q3 <- 6 - survey$Q3
survey$Q7 <- 6 - survey$Q7
anxiety <- rowSums(survey[paste0("Q", 1:10)], na.rm = FALSE)
support <- rowSums(survey[paste0("Q", 11:22)], na.rm = FALSE)

freshman <- survey$grade == 1 & !is.na(anxiety)
female <- anxiety[freshman & survey$gender == 2]
male <- anxiety[freshman & survey$gender == 1]
welch <- t.test(female, male, alternative = "two.sided", paired = FALSE,
                var.equal = FALSE, conf.level = 0.95)

# Both totals contain ties. Use average ranks and the two-sided t approximation.
paired <- survey$gender == 2 & complete.cases(anxiety, support)
spearman <- cor.test(anxiety[paired], support[paired], method = "spearman",
                     alternative = "two.sided", exact = FALSE, continuity = FALSE)

values <- c(female_n = length(female), male_n = length(male),
            female_mean = mean(female), male_mean = mean(male),
            difference = mean(female) - mean(male),
            ci_low = welch$conf.int[1], ci_high = welch$conf.int[2],
            t = unname(welch$statistic), df = unname(welch$parameter),
            welch_p = welch$p.value, pairs_n = sum(paired),
            rho = unname(spearman$estimate), spearman_p = spearman$p.value)
stopifnot(all(is.finite(values)))
writeLines(sprintf("%s=%.17g", names(values), values))
