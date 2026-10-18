# Retrieval demo (2026-10-18T15:58:14+00:00)
Models: gemini-2.5-flash (generation), gemini-embedding-001 (768-d). Bank: 1000 questions, version questions-v1.

## Input
- JD: Data Scientist - Algorithms, Community Support — Airbnb (Source: https://careers.airbnb.com/positions/8031901?gh_jid=8031901, fetched 2026-10-14 from the public Greenhouse Job Board API) Overview Airbnb was born in 2007 …
- Resume: # Jordan Lee jordan.lee@example.com | (555) 010-0142 | Springfield, USA | jordanlee.example.com *Fictional sample résumé for testing. All people, companies and numbers are invented.* ## …

## Step 1: Gemini extracts a profile
- role: Data Scientist - Algorithms, Community Support → families ['data_scientist'], seniority entry
- competencies: Deep technical fluency in LLM/ML; Bias toward action and impact; Comfort with ambiguity; Building scalable, scientific solutions; State-of-the-art knowledge of AI/ML models; Fluency in Python/R and SQL
- resume anchors: Data Analyst Intern at Brightpath Grocery; Analytics Intern at Cedar Health Network; Dining Hall Demand Forecasting Project; Course Review Explorer Personal Project; Vice President of Halden Data Science Club
- gaps to probe: Lack of explicit LLM expertise and experience with advanced AI/ML models as required; Limited experience in deploying production-level LLM/ML models in an industry setting; Does not meet the 2+ years of relevant industry experience requirement (currently an undergraduate intern); Does not hold a Master's degree or PhD as preferred by the role

## Step 2: three query texts are embedded (weights 0.5 / 0.3 / 0.2)
1. Target role: Data Scientist - Algorithms, Community Support Role families: data_scientist Critical job tasks: Implement advanced techniques to automate LLM evaluation; Scale high-quality synthetic datasets curation for LLM training and evaluation; Build LLM/ML models to understand customer issues and identify …
2. Candidate resume evidence: Data Analyst Intern at Brightpath Grocery: Analyzed an A/B test for a delivery-fee discount, automated weekly operations reports with Python and SQL, built a customer churn dashboard in Looker, wrote dbt models, and presented findings to leadership.; …
3. Behavioral gaps to probe: Lack of explicit LLM expertise and experience with advanced AI/ML models as required; Limited experience in deploying production-level LLM/ML models in an industry setting; Does not meet the 2+ years of relevant industry experience requirement (currently …

## Step 3: retrieved context (top 20 of 20 after the role filter)

| # | score | semantic | role | type | question (first 20 words) |
|---|---|---|---|---|---|
| 1 | 0.686 | 0.682 | data_scientist | role_experience | A manager asks you to “use machine learning to reduce customer churn.” What do you ask before you touch any … |
| 2 | 0.686 | 0.682 | data_scientist | resume_deep_dive | Walk me through a data science project from the original business question to what happened after it was delivered. What … |
| 3 | 0.671 | 0.661 | data_scientist | behavioral | Tell me about an experiment whose result surprised you or the team. How did you check it before you reported … |
| 4 | 0.670 | 0.659 | data_scientist | role_experience | When a randomized test isn’t possible, how do you estimate the effect of a change? |
| 5 | 0.669 | 0.656 | data_scientist | behavioral | Tell me about a time you recommended against building a model, or replaced one with something simpler. |
| 6 | 0.666 | 0.650 | data_scientist | role_experience | Before you commit weeks to a project, how do you judge whether it is worth doing? |
| 7 | 0.661 | 0.644 | data_scientist | situational | How would you design an A/B test for a change to a sign-up page? Talk me through the decisions you … |
| 8 | 0.661 | 0.644 | data_scientist | role_experience | A product team wants to stop a test early because the new version is ahead after three days. What do … |
| 9 | 0.518 | 0.646 | generic | behavioral | Tell us about a time you had to define a problem, collect and analyze the data, and draw a conclusion. … |
| 10 | 0.512 | 0.633 | generic | behavioral | Discuss a time you stepped into a challenging situation, took charge, fostered collaboration and achieved quality results. |
| 11 | 0.510 | 0.628 | generic | behavioral | What are your standards of success in your job? |
| 12 | 0.509 | 0.630 | generic | behavioral | By providing examples, convince us that you can adapt to a wide variety of people, situations, and environments. |
| 13 | 0.508 | 0.626 | generic | behavioral | Tell us about an instance when you played an integral role in helping a team (or work group) recover and … |
| 14 | 0.507 | 0.627 | generic | behavioral | How do you ensure that all stakeholders have a voice in process of enacting new standards and practices? Can you … |
| 15 | 0.507 | 0.627 | generic | behavioral | Describe for us what diversity, equity and inclusion mean to you, and why each are important. Provide examples of how … |
| 16 | 0.506 | 0.626 | generic | behavioral | Please describe the ways you have promoted diversity, equity, and inclusion in your current or previous position(s). |
| 17 | 0.506 | 0.624 | generic | behavioral | When getting to know a new place, how do you go about seeking to understand it, its culture, its strengths … |
| 18 | 0.506 | 0.622 | generic | behavioral | Tell us about a time you were able to create agreement and shared purpose from a scenario/situation in which all … |
| 19 | 0.506 | 0.621 | generic | behavioral | Tell us about a time you were part of a project for which you had a better idea or resolution … |
| 20 | 0.506 | 0.620 | generic | behavioral | Tell us about a specific time you worked to improve internal and external communications with stakeholders. How did you balance … |

## Step 4: Gemini selects from the retrieved candidates (cannot rewrite them)

- retrieval rank 2: Walk me through a data science project from the original business question to what happened after it was delivered. What was your part?
  - why: This 'resume_deep_dive' question is excellent for probing a concrete resume anchor, specifically the candidate's 'Data Analyst Intern at Brightpath Grocery' experience which involved A/B testing and data analysis. It assesses end-to-end project understanding, problem framing, and business impact, which are key competencies.
- retrieval rank 1: A manager asks you to “use machine learning to reduce customer churn.” What do you ask before you touch any data?
  - why: This 'role_experience' question directly addresses the candidate's ability to frame a business problem, handle ambiguity, and think critically before diving into technical solutions, which aligns with 'Comfort with ambiguity' and 'Bias toward action and impact' competencies. It also provides a context for discussing ML applications.
- retrieval rank 4: When a randomized test isn’t possible, how do you estimate the effect of a change?
  - why: This 'role_experience' question directly probes the candidate's understanding of causal inference, which is an identified gap. It assesses their 'statistics_and_experimentation' competency and their ability to think about robust analytical methods beyond simple A/B tests.
- retrieval rank 5: Tell me about a time you recommended against building a model, or replaced one with something simpler.
  - why: This 'behavioral' question assesses the candidate's product-oriented mindset, their ability to prioritize business value over technical complexity, and their 'Bias toward action and impact'. It helps understand their judgment in recommending simpler solutions or challenging unnecessary model building.

Coverage: The selected questions aim to assess the candidate's problem-framing abilities, business acumen, statistical rigor, and product-oriented thinking. 'beatview_3c2614c2cfc3' allows for a deep dive into a past project, specifically targeting their A/B testing experience from their internship, and can also reveal their project management and communication skills. 'beatview_0ccf0a8744a5' probes their approach to ambiguous business problems involving machine learning, assessing their ability to define scope and impact before technical work. 'beatview_128b541b27f4' directly addresses the gap in causal inference skills, a critical aspect of data science. Finally, 'beatview_9ecdd736c3b7' evaluates their judgment in balancing model complexity with business value, reflecting a product-oriented mindset and bias toward action. Together, these questions provide a comprehensive view of the candidate's practical data science skills and their alignment with the target role's competencies, while also tou

Timings (s): [{'kind': 'generate', 'seconds': 18.5}, {'kind': 'embed', 'seconds': 10.37}, {'kind': 'generate', 'seconds': 20.82}]

Full prompts and raw model responses are in the matching .json file.
